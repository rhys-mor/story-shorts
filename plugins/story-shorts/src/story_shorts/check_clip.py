"""`story-shorts check-clip`: continuity check of generated takes, before one is kept.

Two passes per take: free local measurements (length, 9:16 or 16:9, audio, frozen head or tail, motion, sudden
jumps, how closely the first frame matches the previous shot's kept cut frame), then a Gemini review of
stills taken every half second (about US$0.01 per clip). Reports go to qc/clips/<shot>_<take>.json and .md,
and the verdict is added to the take's row in 04_prompts/<shot>.md."""
import json
import re
import subprocess
from pathlib import Path

from story_shorts import clay, media, spend
from story_shorts.characters import model_sheets
from story_shorts.clay_compare import clay_drift
from story_shorts.project import ProjectError, find_root, load_config, load_key
from story_shorts.review import (Flag, GeminiReviewer, ReviewFailed, imread, jpeg, needs_review, print_dry_run, stills,
                                 write_report)
from story_shorts.shotfile import SHOT_ID, TRIMMED_TO, kept_take, parse_shot, takes

KIND = "clips"
CATEGORIES = ["object_permanence", "identity", "scale", "set_continuity", "logic_physics",
              "anatomy", "prompt", "rules", "other"]
SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["keep", "fix", "reject"]},
        "score": {"type": "number"},
        "summary": {"type": "string"},
        "issues": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "t": {"type": "number"},
                "category": {"type": "string", "enum": CATEGORIES},
                "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                "what": {"type": "string"},
            },
            "required": ["t", "category", "severity", "what"],
        }},
    },
    "required": ["verdict", "score", "summary", "issues"],
}

# Calibrated on a real clay and its Omni restyles (edge_corr is the mean over samples every 0.5 s; at 360p):
#   a good restyle of a 5 s rack-focus test: mean 0.42, min -0.02 (the focus blur wipes the edges for a moment, so
#     only the mean is judged), offset 0.21 s (the blur also skews the motion curve);
#   a good restyle, the first usable one of a 4.5 s shot: mean 0.58, min 0.47, offset 0.0 s;
#   the same clay against a restyle of a different shot: mean 0.06, min -0.01 (offset meaningless).
# A mean below EDGE_CORR_HIGH is a different layout; below EDGE_CORR_MEDIUM it has drifted. The offset limit sits
# above the rack-focus test's 0.21 s.
EDGE_CORR_MEDIUM = 0.30
EDGE_CORR_HIGH = 0.20
OFFSET_FLAG_S = 0.30


def layout_timing_flags(drift: dict) -> list:
    """Flags for a take's drift from its clay (see clay_compare.clay_drift)."""
    flags, mean = [], drift["mean_edge_corr"]
    if mean is None:  # every sample was blank: no layout judgement
        pass
    elif mean < EDGE_CORR_HIGH:
        flags.append(Flag("layout", "high", f"layout differs from the clay (edge match {mean:.2f}): "
                          "the restyle redrew the shot"))
    elif mean < EDGE_CORR_MEDIUM:
        flags.append(Flag("layout", "medium", f"layout drifted from the clay (edge match {mean:.2f})"))
    if abs(drift["offset_s"]) > OFFSET_FLAG_S:
        flags.append(Flag("timing", "medium", f"motion is {drift['offset_s']:+.2f}s off the clay's timing "
                          "(positive: later)"))
    return flags


def _spec(root: Path) -> dict:
    f = Path(root) / "04_prompts" / "shots.json"
    if not f.is_file():
        return {"shots": []}
    try:
        spec = json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ProjectError(f"04_prompts/shots.json is not valid JSON: {e}") from None
    if not isinstance(spec, dict) or not isinstance(spec.get("shots"), list):
        raise ProjectError('04_prompts/shots.json: expected an object with a "shots" list')
    return spec


def _previous_id(sid: str, spec: dict, shot) -> "str | None":
    """The shot this one follows: the one it is chained from, else the one before it in shots.json."""
    if shot.chain_from:
        return shot.chain_from
    order = [s.get("id") for s in spec["shots"] if isinstance(s, dict)]
    if sid in order and order.index(sid) > 0:
        return order[order.index(sid) - 1]
    return None


def _state(spec: dict, sid: str) -> str:
    return next((s.get("state", "") for s in spec["shots"] if isinstance(s, dict) and s.get("id") == sid), "")


def planned_length(root, shot, row) -> tuple:
    """(seconds, trimmed): how long a take should be, and whether it was cut to exactly that length.

    A Blender take is trimmed to its clay's real length, which its notes record ("trim to 4.5s"; the clay's
    clay.json when they don't), so it should be exactly that long. Any other take is planned at the shot's length."""
    if shot.route == "blender":
        m = TRIMMED_TO.search(row.notes) if row else None
        if m:
            return float(m.group(1)), True
        try:
            return float(json.loads(clay.clay_paths(root, shot.id).json.read_text(encoding="utf-8"))["real_s"]), True
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return shot.duration, False


def local_checks(clip, planned_s, prev_last=None, aspect="9:16", *, trimmed=False) -> tuple:
    """Free measurements: (flags, metrics).

    `trimmed`: the clip was cut to exactly `planned_s` (a Blender take, cut to its clay's real length), so a video
    more than 0.1 s short of it came back short from the model: a high flag."""
    import cv2
    import numpy as np

    media.require_ffmpeg()
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type,width,height,duration",
                        "-of", "json", str(clip)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    try:
        info = json.loads(r.stdout)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        dur = float(info["format"]["duration"])
    except (ValueError, KeyError, StopIteration):
        raise ProjectError(f"could not read {Path(clip).name} as a video") from None
    try:
        video_s = float(v["duration"])
    except (KeyError, ValueError):
        video_s = dur
    vol = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(clip), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                         errors="replace").stderr
    mean = re.search(r"mean_volume: ([-\d.]+) dB", vol)

    cap, prev, diffs, first = cv2.VideoCapture(str(clip)), None, [], None
    fps = cap.get(cv2.CAP_PROP_FPS) or media.FPS
    while True:
        ok, f = cap.read()
        if not ok:
            break
        g = cv2.cvtColor(cv2.resize(f, (180, 320)), cv2.COLOR_BGR2GRAY).astype(np.int16)
        if first is None:
            first = f
        if prev is not None:
            diffs.append(float(np.abs(g - prev).mean()))
        prev = g
    cap.release()
    d = np.array(diffs)
    q = max(1, round(fps / 2))  # half a second
    still = 0.6  # mean grey-level change per frame below this reads as frozen
    median = float(np.median(d)) if len(d) else 0.0
    jumps = [round((i + 1) / fps, 2) for i, x in enumerate(d) if x > max(12.0, 6 * median)]

    match = None
    if prev_last is not None and first is not None:
        a = imread(prev_last)
        if a is not None:
            a = cv2.cvtColor(a, cv2.COLOR_BGR2HSV)
            b = cv2.cvtColor(cv2.resize(first, (a.shape[1], a.shape[0])), cv2.COLOR_BGR2HSV)
            ha, hb = (cv2.calcHist([x], [0, 1], None, [30, 32], [0, 180, 0, 256]) for x in (a, b))
            match = round(float(cv2.compareHist(cv2.normalize(ha, ha), cv2.normalize(hb, hb), cv2.HISTCMP_CORREL)), 2)

    flags = []
    if trimmed and video_s < planned_s - 0.1:
        flags.append(Flag("length", "high", f"length {video_s:.2f}s, short of the {planned_s:g}s it was trimmed to "
                          "(the clay's length): the restyle came back short"))
    elif abs(dur - planned_s) > 0.6:
        flags.append(Flag("length", "medium", f"length {dur:.1f}s, planned {planned_s}s"))
    aw, ah = (int(n) for n in aspect.split(":"))
    if v["width"] * ah != v["height"] * aw:
        flags.append(Flag("shape", "high", f"not {aspect} ({v['width']}x{v['height']})"))
    if not mean:
        flags.append(Flag("audio", "medium", "no audio track"))
    elif float(mean.group(1)) < -55:
        flags.append(Flag("audio", "medium", f"audio nearly silent ({mean.group(1)} dB)"))
    if len(d) > 2 * q and d[:q].mean() < still:
        flags.append(Flag("frozen", "medium", "frozen first half second", 0.0))
    if len(d) > 2 * q and d[-q:].mean() < still:
        flags.append(Flag("frozen", "medium", "frozen last half second", round(dur - 0.5, 2)))
    if len(d) and median < still:
        flags.append(Flag("motion", "medium", "almost no motion in the whole clip"))
    for t in jumps[:5]:
        flags.append(Flag("jump", "high", f"sudden jump at {t}s", t))
    metrics = {
        "duration_s": round(dur, 2), "size": f"{v['width']}x{v['height']}",
        "mean_volume_db": float(mean.group(1)) if mean else None,
        "motion_head": round(float(d[:q].mean()), 2) if len(d) else None,
        "motion_mid": round(median, 2), "motion_tail": round(float(d[-q:].mean()), 2) if len(d) else None,
        "jumps_s": jumps, "first_frame_match_prev": match,
    }
    return flags, metrics


def intended_images(root: Path, shot, limit: int = 6) -> list:
    """The shot's own start/end frames or ingredient images: what the clip was asked to look like."""
    if shot.chain_from:  # starts from the previous shot's last frame, which is passed separately
        names = ([shot.chain_end] if shot.chain_end else []) + list(shot.attach)
    else:
        names = list(shot.frames) + list(shot.attach)
    paths = [Path(root) / n for n in names]
    return [p for p in paths if p.is_file()][:limit]


def resolution_text(res: str, size: str) -> str:
    """How the review prompt names the take's resolution: its Takes row's res (e.g. 720p) and its
    measured size (e.g. 720x1280); "low-resolution" when its short side is under 720 px."""
    try:
        low = min(int(x) for x in size.split("x")) < 720
    except ValueError:
        low = False
    name = " ".join(x for x in (res, f"({size})" if res else size) if x)
    return ("a low-resolution " if low else "a ") + name


def build_prompt(shot, spec, prev_id, have_prev, layout: list, resolution: str = "a", have_sheets: bool = False) -> str:
    entry = next((s for s in spec["shots"] if isinstance(s, dict) and s.get("id") == shot.id), {})
    prev_entry = next((s for s in spec["shots"] if isinstance(s, dict) and s.get("id") == prev_id), {})
    same_scene = bool(prev_id) and prev_entry.get("scene") == entry.get("scene")
    rules = "\n".join(f"- {r}" for r in spec.get("continuity_rules", []))
    if have_prev:
        context = (f"The image labelled PREVIOUS SHOT is the last frame of shot {prev_id}. "
                   + ("This shot continues the same scene, so the set, the lighting, the props and where everything is "
                      "must follow on from it; a change of camera angle is fine, but the place and its contents must "
                      "not change." if same_scene else
                      "This shot is in a new place, so compare only the story state carried over: what each character "
                      "is wearing and the state of the props."))
    else:
        context = "There is no previous shot to compare with."
    sheets = ("\n\nThe images labelled CHARACTER MODEL SHEETS show each character's true design: head-to-body "
              "proportions, limb length, shapes, colours and wardrobe. A character in the clip who differs from "
              "its model sheet is identity drift even when the clip matches the start frame, because the start "
              "frame can itself be off-model. Report it as high when a viewer would see a different character "
              "(for example a body much bigger or smaller against the head than on the sheet, or longer limbs)."
              if have_sheets else "")
    legend = "\n".join(f"{i}. {label}" for i, label in enumerate(layout, 1))
    return f"""You are the script supervisor of a short film. The images attached before this text are, in order:
{legend}

Study the stills of this generated clip for shot {shot.id} one by one, in time order, and find every continuity error and generation flaw. Compare each still with the one before it: that is where things pop in, vanish or change.

What this shot must show (continuity line):
{entry.get('state', '')}

The prompt it was generated from:
{shot.prompt}

Rules for the whole film:
{rules}

{context}

Check: object permanence (anything appearing, vanishing, duplicating or changing shape or colour without cause), identity drift (a character's look, colours, wardrobe or proportions changing), scale (sizes that contradict the rules or change during the clip), set continuity (the place changing during the clip or not following the previous shot), logic and physics (impossible actions, passing through solid things, floating, wrong direction of travel), anatomy (extra or missing ears, eyes, limbs, melting faces), prompt adherence (the asked action or camera move not happening, or something unasked happening) and the film's rules.

The images labelled REFERENCES are what this shot was generated from (its start and end frames, or its ingredient images): they show the intended look, set and sizes, so anything that matches them is not a flaw, except a character that differs from its model sheet. Judge only the clip stills; never report something seen only in a reference.{sheets}

This is {resolution} take watched on a phone. Ignore details too small to read at that size unless they are clearly wrong. Severity: "high" = a viewer notices it on the first watch and it breaks the story or the world (a character or object vanishes, appears or changes, the place changes, a wrong size that is obvious, a broken rule); "medium" = noticeable on a second look; "low" = a nitpick.

Report only real problems you can see, each with the time in seconds. Do not report the intended art style itself as a flaw. Answer as JSON only:
{{"verdict": "keep" | "fix" | "reject", "score": 0-10, "summary": "one sentence", "issues": [{{"t": seconds, "category": one of {CATEGORIES}, "severity": "high" | "medium" | "low", "what": "the problem"}}]}}
"keep" means usable as is, "fix" means usable after a trim or an edit, "reject" means generate again."""


QC_PHRASE = re.compile(r"\s*QC: \w+ [\d.?]+/10, \d+ issues \(\d+ high\)")


def note_take(root: Path, sid: str, take: str, text: str) -> None:
    f = Path(root) / "04_prompts" / f"{sid}.md"
    if not f.is_file():
        raise ProjectError(f"no prompt file for {sid}: expected 04_prompts/{sid}.md")
    lines = f.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if re.match(rf"\|\s*{take}\s*\|", line):
            cells = line.split("|")
            if len(cells) < 5:
                continue
            notes = QC_PHRASE.sub("", cells[4]).strip()  # only the QC phrase: the user's trim/head notes stay
            cells[4] = f" {notes} QC: {text} "
            lines[i] = "|".join(cells)
    with open(f, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


def _check_one(root, clip, sid, take, spec, reviewer, cfg, local_only) -> Path:
    shot = parse_shot(root, sid)
    prev_id = _previous_id(sid, spec, shot)
    qc = Path(root) / "qc" / KIND
    prev_clip = prev_take = prev_last = None
    if prev_id:
        prev_clip, prev_take = kept_take(root, prev_id)
    if prev_clip:
        qc.mkdir(parents=True, exist_ok=True)
        out = qc / f"{prev_clip.stem}_last.png"
        prev_last = (media.cut_frame(prev_clip, prev_take.trim, out) if prev_take.trim is not None
                     else media.last_frame(prev_clip, out))

    row = next((t for t in takes(root, sid) if t.take == take), None)
    planned_s, trimmed = planned_length(root, shot, row)
    flags, metrics = local_checks(clip, planned_s, prev_last, cfg.aspect, trimmed=trimmed)
    extra = {"clip": clip.name, "previous": prev_clip.name if prev_clip else None, "local": metrics, "notes": []}
    if shot.route == "blender":
        clay_mp4 = clay.clay_paths(root, sid).mp4
        if clay_mp4.is_file():
            drift = clay_drift(clip, clay_mp4, planned_s)
            flags += layout_timing_flags(drift)
            metrics["clay_edge_corr_mean"] = drift["mean_edge_corr"]
            metrics["clay_offset_s"] = drift["offset_s"]
            m = drift["mean_edge_corr"]
            extra["notes"].append(f"vs clay: edge match {'n/a' if m is None else f'{m:.2f}'}, "
                                  f"offset {drift['offset_s']:+.2f}s")
    if metrics["first_frame_match_prev"] is not None:
        extra["notes"].append(f"first frame vs previous last frame: {metrics['first_frame_match_prev']}")

    qc_note = None
    if not local_only:
        frames = stills(clip)
        images = [data for _, data in frames]
        layout = [f"CLIP frame at {t:.1f}s" for t, _ in frames]
        if prev_last:
            images.append(jpeg(prev_last))
            layout.append("PREVIOUS SHOT, last frame")
        for r in intended_images(root, shot):
            images.append(jpeg(r, 512))
            layout.append(f"REFERENCES this shot was generated from: {r.name}")
        sheets = model_sheets(root, f"{shot.prompt} {_state(spec, sid)}")
        for r in sheets:
            images.append(jpeg(r, 768))
            layout.append(f"CHARACTER MODEL SHEETS (each character's true design): {r.parent.name}/{r.name}")
        res = row.res if row else clip.stem.split("_")[-1]
        prompt = build_prompt(shot, spec, prev_id, bool(prev_last), layout, resolution_text(res, metrics["size"]),
                              bool(sheets))
        billed = False
        try:
            review = reviewer.review(images, prompt, SCHEMA)
            billed = True
            issues = review.get("issues", [])
            if not isinstance(issues, list):
                raise ValueError("issues is not a list")
            parsed = [Flag(str(i.get("category", "other")), str(i.get("severity", "low")), str(i.get("what", "")),
                           i.get("t") if isinstance(i.get("t"), (int, float)) else None) for i in issues]
        except Exception as e:  # network, quota, or a reply that is not what was asked for
            billed = billed or (isinstance(e, ReviewFailed) and e.billed)
            reason = str(e)[:200] or type(e).__name__
            extra["review"] = {"verdict": "error", "summary": f"review failed: {reason}", "issues": [], "billed": billed}
            extra["notes"].append(f"review failed: {reason}")
        else:
            review["model"] = cfg.models["review"]
            if billed:  # money first: the spend line goes in before the take row is touched
                spend.record(root, "check-clip", f"{sid}_{take}", cfg.prices["review_call"], "review call")
                billed = False
            extra["review"] = review
            flags += parsed
            extra["summary"] = f"{review.get('verdict')} {review.get('score', '?')}/10 - {review.get('summary', '')}"
            high = sum(1 for f in parsed if f.severity == "high")
            qc_note = f"{review.get('verdict')} {review.get('score', '?')}/10, {len(parsed)} issues ({high} high)"
        if billed:
            spend.record(root, "check-clip", f"{sid}_{take}", cfg.prices["review_call"], "review call")
    md = write_report(root, KIND, f"{sid}_{take}", flags, extra)
    print(f"{clip.name}  (previous: {extra['previous'] or 'none'})")
    for f in flags:
        print(f"  [{f.severity}] {f.category}: {f.text}")
    for n in extra["notes"]:
        print(f"  {n}")
    if qc_note:  # last: spend and the report are already on disk if this raises
        note_take(root, sid, take, qc_note)
    return md


def _check_all(root, items, local_only, reviewer, dry_run=False) -> list:
    cfg = load_config(root)
    if dry_run:
        print_dry_run("check-clip", [f"{sid}_{take}  ({Path(clip).name})" for clip, sid, take in items],
                      0 if local_only else len(items), cfg.prices["review_call"])
        return []
    media.require_ffmpeg()
    spec = _spec(root)
    if not local_only and reviewer is None:
        reviewer = GeminiReviewer(load_key(root), cfg.models["review"])  # a missing key stops before any work
    return [_check_one(root, clip, sid, take, spec, reviewer, cfg, local_only) for clip, sid, take in items]


def check_clip(root, sid, *, take=None, local_only=False, reviewer=None, dry_run=False) -> list:
    """Check the takes of shot `sid` (one take, or all); returns the .md report paths ([] for a dry run)."""
    root = Path(root)
    clips = sorted((root / "05_generations").glob(f"{sid}_{take or 'T*'}_*.mp4"))
    if not clips:
        raise ProjectError(f"no clips to check for {sid}" + (f" {take}" if take else ""))
    return _check_all(root, [(c, sid, c.stem.split("_")[1]) for c in clips], local_only, reviewer, dry_run)


def _pending(root: Path, item: str, local_only: bool) -> bool:
    """No report yet, or (when a review is wanted) no review in it, or a review that failed before it was billed."""
    return needs_review(root / "qc" / KIND / f"{item}.json", local_only)


def check_all_pending(root, *, local_only=False, reviewer=None, dry_run=False) -> list:
    """Every take that has no report yet, shots in shots.json order."""
    root = Path(root)
    found = {}
    for p in (root / "05_generations").glob("S*_T*_*.mp4"):
        parts = p.stem.split("_")
        if (len(parts) >= 3 and re.fullmatch(SHOT_ID, parts[0])
                and _pending(root, f"{parts[0]}_{parts[1]}", local_only)):
            found.setdefault(parts[0], []).append((p, parts[0], parts[1]))
    if not found:
        raise ProjectError("no clips to check: every take already has a report")
    order = [s.get("id") for s in _spec(root)["shots"] if isinstance(s, dict)]
    ids = [i for i in order if i in found] + [i for i in found if i not in order]
    return _check_all(root, [it for i in ids for it in sorted(found[i])], local_only, reviewer, dry_run)


def register(sub) -> None:
    p = sub.add_parser("check-clip", help="Continuity check of generated takes (a review call costs about US$0.01).")
    p.add_argument("shot", nargs="?", help="shot id, e.g. S03")
    p.add_argument("--take", help="one take, e.g. T02")
    p.add_argument("--all", action="store_true", help="every take that has no report yet")
    p.add_argument("--local-only", action="store_true", help="free measurements only, no review call")
    p.add_argument("--dry-run", action="store_true", help="list the takes it would check and the estimate; send nothing")


def run(args) -> int:
    root = find_root()
    if args.all:
        check_all_pending(root, local_only=args.local_only, dry_run=args.dry_run)
        return 0
    if not args.shot:
        raise ProjectError("give a shot id (check-clip S03) or --all")
    if not re.fullmatch(SHOT_ID, args.shot):
        raise ProjectError(f"{args.shot!r} is not a shot id (expected something like S01 or S10a)")
    if args.take and not re.fullmatch(r"T\d+", args.take):
        raise ProjectError(f"{args.take!r} is not a take id (expected something like T04)")
    check_clip(root, args.shot, take=args.take, local_only=args.local_only, dry_run=args.dry_run)
    return 0
