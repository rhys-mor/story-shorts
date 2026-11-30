"""`story-shorts prompts`: build the Flow prompt for every shot, 04_prompts/S01.md, S02.md, ...

Each shot in shots.json fills the fields of 04_prompts/prompt-template.md. "{NAME}" is replaced
from the variables file (default 02_references/refs.json) plus shots.json's own "variables", and
"@file.md#Heading" reads the quoted (> ...) lines under that heading. Anything under a file's
"## Takes" heading (the take log) is kept when the file is rebuilt.

A shot's "route" is "blender" (the default: Omni restyles the shot's approved clay, so it needs no "mode")
or "frames" (start frames or ingredients, with a "mode").
"""
import json
import re
from pathlib import Path

from story_shorts import clay
from story_shorts.jobs import resolve_spec
from story_shorts.project import ProjectError, find_root
from story_shorts.shotfile import CLAY_MODE, SHOT_ID, TAKES_HEADER
from story_shorts.variables import expand

SHOTS_FILE = "04_prompts/shots.json"
DEFAULT_VARIABLES_FROM = "02_references/refs.json"
FIELDS = [
    ("camera", "SHOT & CAMERA"),
    ("style", "STYLE"),
    ("lighting", "LIGHTING"),
    ("location", "LOCATION"),
    ("action", "ACTION"),
    ("voice", "VOICE"),
    ("sound", "SOUND"),
    ("text", "ON-SCREEN TEXT"),
]
MODES = {
    "T2V": "Text→Video",
    "F2V": "Frames→Video",
    "ING": "Ingredients→Video",
    "EXT": "Extend",
    "V2V": "Video→Video",
}
ROUTES = ("blender", "frames")
DEFAULT_ROUTE = "blender"


def _load(root: Path, shots_path: Path) -> dict:
    path = shots_path if shots_path.is_absolute() else root / shots_path
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ProjectError(f"shots file not found: {path}") from None
    except json.JSONDecodeError as e:
        raise ProjectError(f"{path.name} is not valid JSON: {e}") from None
    _check(spec, _shown(root, path))
    ref = spec.setdefault("variables_from", DEFAULT_VARIABLES_FROM)
    if not (root / ref).exists():
        print(f"warn  {ref} not found: building with no shared variables")
        del spec["variables_from"]
    return resolve_spec(root, spec, read_style=False)


def _shown(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return path.name


def _check(spec, name: str) -> None:
    """Check every shot before any file is written, so a bad shot never leaves a half-built set of prompts."""
    if not isinstance(spec, dict):
        raise ProjectError(f'{name}: expected a JSON object with a "shots" list')
    shots, defaults = spec.get("shots"), spec.get("defaults", {})
    if not isinstance(shots, list) or not all(isinstance(s, dict) for s in shots):
        raise ProjectError(f'{name}: "shots" must be a list of shot objects')
    if not isinstance(defaults, dict):
        raise ProjectError(f'{name}: "defaults" must be an object')
    for index, raw in enumerate(shots):
        sid = raw.get("id")
        if not isinstance(sid, str) or not re.fullmatch(SHOT_ID, sid):
            raise ProjectError(f'{name}: shot {index + 1} has "id" {sid!r}; expected a shot id like S01 or S10a')
        shot = {**defaults, **raw}
        dur = shot.get("dur")
        if not isinstance(dur, str) or not re.fullmatch(r"\d+s", dur):
            raise ProjectError(f'{name}: {sid} has "dur" {dur!r}; expected whole seconds such as "6s"')
        route = shot.get("route", DEFAULT_ROUTE)
        if route not in ROUTES:
            raise ProjectError(f'{name}: {sid} has "route" {route!r}; expected "blender" or "frames"')
        chain = bool(shot.get("chain"))
        if route == "blender":  # anything that would be sent on the Frames route must not be silently dropped
            if chain or shot.get("frames"):
                raise ProjectError(f'{name}: {sid} is a Blender shot (the default route): Omni restyles its clay, so '
                                   'it takes no "frames" or "chain"; give it "route": "frames" to start from frames')
        elif not chain and not shot.get("mode"):
            raise ProjectError(f'{name}: {sid} has no "mode" ({", ".join(MODES)}); only a chained shot can leave it out')
        for key, _label in FIELDS:
            if key not in shot:
                raise ProjectError(f"{name}: {sid}: no '{key}' field (set it on the shot or in defaults)")
        if chain and index == 0:
            raise ProjectError(f"{name}: {sid} is chained, but it is the first shot")


def _build(root: Path, shots_path: Path | None, only: str | None) -> tuple[list[Path], int]:
    root = Path(root)
    spec = _load(root, Path(shots_path or SHOTS_FILE))
    variables = spec["variables"]
    defaults = spec.get("defaults", {})
    out_dir = root / spec.get("out_dir", "04_prompts")
    out_dir.mkdir(parents=True, exist_ok=True)
    order = [x["id"] for x in spec["shots"]]
    built, problems, pending = [], 0, []

    for index, shot in enumerate(spec["shots"]):
        sid = shot["id"]
        if only and only not in sid:
            continue
        shot = {**defaults, **shot}
        blender = shot.get("route", DEFAULT_ROUTE) == "blender"
        chain = bool(shot.get("chain"))  # never on a Blender shot: _check saw to it
        clay_mp4 = clay.clay_paths(root, sid).mp4.relative_to(root).as_posix() if blender else None
        files = [f"02_references/{p}.png" for p in shot.get("attach", [])]
        files += [f"03_frames/{p}.png" for p in shot.get("frames", [])[1 if chain else 0:]]
        files += [clay_mp4] if blender else []
        for f in files:
            if not (root / f).exists():
                print(f"warn  {sid}: missing {f}")

        lines = []
        for key, label in FIELDS:  # every field is there: _check saw to it
            text = re.sub(r"\s+", " ", expand(shot[key], variables)).strip()
            left = re.findall(r"\{[A-Z_]+\}", text)
            if left:
                print(f"error {sid}: unknown variable(s) {' '.join(left)} in {key}")
                problems += 1
            lines.append(f"{label}: {text}")
        prompt = "\n".join(lines)

        if blender:
            mode = CLAY_MODE
        else:
            mode = "Frames→Video (chained)" if chain else MODES.get(shot["mode"], shot["mode"])
        head = [f"# {sid} · {shot['dur']} · {mode}", ""]
        if blender:  # what Omni restyles; `story-shorts shot` sends it only once it is approved
            head.append(f"**Clay:** `{clay_mp4}`")
        elif chain:
            prev = order[index - 1]  # never the first shot: _check saw to it
            end = f" · end `03_frames/{shot['frames'][1]}.png`" if shot.get("frames") else ""
            head.append(f"**Frames:** start = the last frame of the kept {prev} take (chained){end}")
        elif shot.get("frames"):
            start, *end = shot["frames"]  # a start frame alone lets Omni animate freely to the end
            head.append(f"**Frames:** start `03_frames/{start}.png`"
                        + (f" · end `03_frames/{end[0]}.png`" if end else ""))
        if shot.get("attach"):  # sent with the clay, or after the frames of a Frames shot, on the Gemini API
            head.append("**Attach:** " + " · ".join(f"`02_references/{p}.png`" for p in shot["attach"]))
        if shot.get("state"):
            head.append(f"**Continuity:** {shot['state']}")
        if shot.get("notes"):
            head.append(f"**Check:** {shot['notes']}")
        words = len(prompt.split())
        head += ["", f"## Prompt ({words} words)", "", "```", prompt, "```", ""]

        pending.append((out_dir / f"{sid}.md", "\n".join(head) + "\n", words))
    if problems:  # a {VARIABLE} left in a prompt would reach Omni as written: write nothing
        print(f"nothing written: fix the {problems} error(s) above, then run `story-shorts prompts` again")
        return [], problems
    for out, text, words in pending:
        takes = TAKES_HEADER
        if out.exists():
            old = out.read_text(encoding="utf-8")
            if "## Takes" in old:
                takes = old[old.index("## Takes"):]
        out.write_text(text + takes, encoding="utf-8", newline="\n")
        print(f"built  {out.relative_to(root).as_posix()} ({words} words)")
        built.append(out)
    return built, problems


def build_prompts(root, shots_path: Path | None = None, only: str | None = None) -> list[Path]:
    return _build(root, shots_path, only)[0]


def register(sub) -> None:
    p = sub.add_parser("prompts", help=f"Build 04_prompts/Sxx.md from {SHOTS_FILE}.")
    p.add_argument("--only", help="only build shots whose id contains this text")


def run(args) -> int:
    _, problems = _build(find_root(), None, args.only)
    return 1 if problems else 0
