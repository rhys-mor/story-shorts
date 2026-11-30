import json

import pytest

from conftest import spend_lines
from fakes import FakeReviewer
from helpers import make_clip
from story_shorts.check_clip import check_clip
from story_shorts.cli import main
from story_shorts.project import ProjectError
from test_shot import film_with_shots, keep  # noqa: F401

pytestmark = pytest.mark.ffmpeg  # nearly every test here makes or reads a clip

REPLY = {"verdict": "fix", "score": 6, "summary": "one slip",
         "issues": [{"t": 1.0, "category": "identity", "severity": "high", "what": "hat turns blue"},
                    {"t": 1.5, "category": "scale", "severity": "low", "what": "tiny"}]}


def _take(root, sid="S01", take="T01", **kw):
    clip = make_clip(root / "05_generations" / f"{sid}_{take}_360p.mp4", **kw)
    f = root / "04_prompts" / f"{sid}.md"
    f.write_text(f.read_text(encoding="utf-8").rstrip("\n") + f"\n| {take} | 360p |  | api |\n", encoding="utf-8")
    return clip


def _flags(root, item="S01_T01"):
    return json.loads((root / "qc" / "clips" / f"{item}.json").read_text(encoding="utf-8"))["flags"]


def test_frozen_tail_flag(film_with_shots):
    _take(film_with_shots, seconds=6.0, freeze_tail=1.0)
    check_clip(film_with_shots, "S01", local_only=True)
    assert "frozen" in {f["category"] for f in _flags(film_with_shots)}


def test_wrong_shape_flag(film_with_shots):
    _take(film_with_shots, size=(320, 180), seconds=6.0)
    check_clip(film_with_shots, "S01", local_only=True)
    assert [(f["category"], f["severity"]) for f in _flags(film_with_shots) if f["category"] == "shape"] == [("shape", "high")]


def test_gemini_review_report(film_with_shots):
    _take(film_with_shots, seconds=6.0)
    rev = FakeReviewer(REPLY)
    paths = check_clip(film_with_shots, "S01", reviewer=rev)
    assert paths == [film_with_shots / "qc" / "clips" / "S01_T01.md"]
    assert "HIGH" in paths[0].read_text(encoding="utf-8")
    assert (film_with_shots / "qc" / "clips" / "S01_T01.json").exists()
    row = [ln for ln in (film_with_shots / "04_prompts" / "S01.md").read_text(encoding="utf-8").splitlines()
           if ln.startswith("| T01")][0]
    assert "QC: fix 6/10, 2 issues (1 high)" in row
    assert [s["usd"] for s in spend_lines(film_with_shots)] == [0.01]
    images, prompt = rev.calls[0]
    assert images and "S01" in prompt and "hat turns blue" not in prompt


def test_local_only_no_calls(film_with_shots, monkeypatch):
    _take(film_with_shots, seconds=6.0)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (film_with_shots / ".env").unlink()
    check_clip(film_with_shots, "S01", local_only=True)
    assert spend_lines(film_with_shots) == []
    assert (film_with_shots / "qc" / "clips" / "S01_T01.md").exists()


def test_review_failure_keeps_local_report(film_with_shots):
    _take(film_with_shots, seconds=6.0)
    (md,) = check_clip(film_with_shots, "S01", reviewer=FakeReviewer(RuntimeError("quota")))
    assert "review failed: quota" in md.read_text(encoding="utf-8")
    assert spend_lines(film_with_shots) == []


def test_missing_key_stops_before_work(film_with_shots, monkeypatch):
    _take(film_with_shots, seconds=6.0)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (film_with_shots / ".env").unlink()
    with pytest.raises(ProjectError, match="GEMINI_API_KEY"):
        check_clip(film_with_shots, "S01")
    assert not list((film_with_shots / "qc" / "clips").glob("*.json"))


def test_previous_shot_comparison_follows_chain(film_with_shots):
    keep(film_with_shots, "S02", notes="trim 2.0s")
    _take(film_with_shots, "S03", seconds=6.0)
    rev = FakeReviewer(REPLY)
    check_clip(film_with_shots, "S03", reviewer=rev)
    data = json.loads((film_with_shots / "qc" / "clips" / "S03_T01.json").read_text(encoding="utf-8"))
    assert data["previous"] == "S02_T01_360p.mp4"
    assert "PREVIOUS SHOT" in rev.calls[0][1]


def test_all_checks_only_unreported(film_with_shots, monkeypatch, capsys):
    _take(film_with_shots, "S01", seconds=6.0)
    _take(film_with_shots, "S02", seconds=6.0)
    check_clip(film_with_shots, "S01", local_only=True)
    monkeypatch.chdir(film_with_shots)
    assert main(["check-clip", "--all", "--local-only"]) == 0
    out = capsys.readouterr().out
    assert "S02_T01" in out and out.count("S01_T01") == 1
    assert main(["check-clip", "--all", "--local-only"]) == 2


def test_cli_bad_args(film_with_shots, monkeypatch):
    monkeypatch.chdir(film_with_shots)
    assert main(["check-clip"]) == 2
    assert main(["check-clip", "S01", "--local-only"]) == 2  # no clips


def _row(root, take, sid="S01"):
    return [ln for ln in (root / "04_prompts" / f"{sid}.md").read_text(encoding="utf-8").splitlines()
            if ln.startswith(f"| {take} ")][0]


def test_recheck_keeps_user_trim_and_one_qc_phrase(film_with_shots):
    from story_shorts.shotfile import takes

    _take(film_with_shots, seconds=6.0)
    check_clip(film_with_shots, "S01", reviewer=FakeReviewer(REPLY))
    f = film_with_shots / "04_prompts" / "S01.md"
    f.write_text(f.read_text(encoding="utf-8").replace("QC: fix 6/10, 2 issues (1 high)",
                                                       "QC: fix 6/10, 2 issues (1 high) trim 2.0s head 1s"),
                 encoding="utf-8")
    check_clip(film_with_shots, "S01", reviewer=FakeReviewer({**REPLY, "score": 8, "issues": []}))
    row = _row(film_with_shots, "T01")
    assert row.count("QC:") == 1 and "QC: fix 8/10, 0 issues (0 high)" in row
    (t,) = takes(film_with_shots, "S01")
    assert t.trim == 2.0 and t.head == 1.0


def test_note_only_on_the_right_row(film_with_shots):
    _take(film_with_shots, take="T01", seconds=6.0)
    _take(film_with_shots, take="T02", seconds=6.0)
    _take(film_with_shots, take="T03", seconds=6.0)
    check_clip(film_with_shots, "S01", take="T02", reviewer=FakeReviewer(REPLY))
    assert "QC:" in _row(film_with_shots, "T02")
    assert "QC:" not in _row(film_with_shots, "T01") and "QC:" not in _row(film_with_shots, "T03")


def test_all_rereviews_local_only_take(film_with_shots, monkeypatch):
    _take(film_with_shots, seconds=6.0)
    check_clip(film_with_shots, "S01", local_only=True)
    from story_shorts.check_clip import check_all_pending

    with pytest.raises(ProjectError, match="every take already has a report"):
        check_all_pending(film_with_shots, local_only=True)
    rev = FakeReviewer(REPLY)
    (md,) = check_all_pending(film_with_shots, reviewer=rev)
    assert len(rev.calls) == 1 and "HIGH" in md.read_text(encoding="utf-8")
    with pytest.raises(ProjectError, match="every take already has a report"):
        check_all_pending(film_with_shots, reviewer=rev)


def test_spend_recorded_before_note(film_with_shots, monkeypatch):
    from story_shorts import check_clip as cc

    _take(film_with_shots, seconds=6.0)
    monkeypatch.setattr(cc, "note_take", lambda *a, **k: (_ for _ in ()).throw(ProjectError("boom")))
    with pytest.raises(ProjectError, match="boom"):
        check_clip(film_with_shots, "S01", reviewer=FakeReviewer(REPLY))
    assert [s["usd"] for s in spend_lines(film_with_shots)] == [0.01]
    assert (film_with_shots / "qc" / "clips" / "S01_T01.md").exists()
    with pytest.raises(ProjectError, match="every take already has a report"):
        cc.check_all_pending(film_with_shots)


def test_note_take_missing_file(tmp_path):
    from story_shorts.check_clip import note_take

    with pytest.raises(ProjectError, match="S09"):
        note_take(tmp_path, "S09", "T01", "keep 9/10, 0 issues (0 high)")


def test_prompt_states_the_takes_own_resolution(film_with_shots):
    make_clip(film_with_shots / "05_generations" / "S01_T01_720p.mp4", seconds=2.0, size=(720, 1280))
    f = film_with_shots / "04_prompts" / "S01.md"
    f.write_text(f.read_text(encoding="utf-8").rstrip("\n") + "\n| T01 | 720p |  | api |\n", encoding="utf-8")
    rev = FakeReviewer(REPLY)
    check_clip(film_with_shots, "S01", reviewer=rev)
    prompt = rev.calls[0][1]
    assert "720p" in prompt and "720x1280" in prompt and "360p" not in prompt


def test_local_only_in_unicode_space_path(tmp_path, monkeypatch):
    from story_shorts.init import init_project
    from test_shot import build_film

    root = tmp_path / "My Films" / "ショート Á"
    init_project(root, title="Test Film")
    build_film(root)
    keep(root, "S02", notes="trim 2.0s")
    _take(root, "S03", seconds=6.0)
    monkeypatch.chdir(root)
    assert main(["check-clip", "S03", "--local-only"]) == 0
    local = json.loads((root / "qc" / "clips" / "S03_T01.json").read_text(encoding="utf-8"))["local"]
    assert local["first_frame_match_prev"] is not None  # the previous shot's frame was read
    assert local["mean_volume_db"] is not None and local["motion_mid"] > 0


def _no_key(root, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (root / ".env").unlink()
    monkeypatch.chdir(root)


def test_dry_run_lists_takes_and_estimate(film_with_shots, monkeypatch, capsys):
    _take(film_with_shots, "S01", seconds=1.0)
    _take(film_with_shots, "S01", take="T02", seconds=1.0)
    _no_key(film_with_shots, monkeypatch)
    assert main(["check-clip", "S01", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "S01_T01" in out and "S01_T02" in out and "Estimate" in out and "Total US$0.02" in out
    assert main(["check-clip", "--all", "--dry-run"]) == 0
    assert "Total US$0.02" in capsys.readouterr().out
    assert main(["check-clip", "S01", "--take", "T02", "--local-only", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "S01_T02" in out and "S01_T01" not in out and "nothing paid" in out
    assert not list((film_with_shots / "qc" / "clips").glob("*.json")) and spend_lines(film_with_shots) == []


def test_all_retries_unbilled_failed_review_but_not_billed(film_with_shots):
    from story_shorts.check_clip import check_all_pending
    from story_shorts.review import ReviewFailed

    _take(film_with_shots, "S01", seconds=1.0)
    _take(film_with_shots, "S02", seconds=1.0)
    check_clip(film_with_shots, "S01", reviewer=FakeReviewer(RuntimeError("429 quota")))  # never billed
    check_clip(film_with_shots, "S02", reviewer=FakeReviewer(ReviewFailed("bad reply", billed=True)))
    review = {s: json.loads((film_with_shots / "qc" / "clips" / f"{s}_T01.json").read_text(encoding="utf-8"))["review"]
              for s in ("S01", "S02")}
    assert (review["S01"]["billed"], review["S02"]["billed"]) == (False, True)
    rev = FakeReviewer(REPLY)
    (md,) = check_all_pending(film_with_shots, reviewer=rev)
    assert md.name == "S01_T01.md" and len(rev.calls) == 1  # S01 is retried; S02 was paid for, so it is not
    with pytest.raises(ProjectError, match="every take already has a report"):
        check_all_pending(film_with_shots, reviewer=rev)


def _character(root, folder="pip_robot", files=("character-sheet.png", "pose-sheet.png")):
    from PIL import Image

    d = root / "02_references" / "characters" / folder
    d.mkdir(parents=True, exist_ok=True)
    for name in files:
        Image.new("RGB", (40, 40), (9, 9, 9)).save(d / name)
    return d


def test_review_gets_the_named_characters_model_sheet_and_the_stricter_rule(film_with_shots):
    _character(film_with_shots)
    f = film_with_shots / "04_prompts" / "S01.md"
    f.write_text(f.read_text(encoding="utf-8").replace("Hero walks.", "The pip_robot walks."), encoding="utf-8")
    _take(film_with_shots, seconds=2.0)
    rev = FakeReviewer(REPLY)
    check_clip(film_with_shots, "S01", reviewer=rev)
    images, prompt = rev.calls[0]
    assert "CHARACTER MODEL SHEETS (each character's true design): pip_robot/pose-sheet.png" in prompt
    assert "identity drift even when the clip matches the start frame" in prompt
    assert "except a character that differs from its model sheet" in prompt
    assert prompt.count("\n") and len(images) == len([ln for ln in prompt.splitlines() if ln[:1].isdigit() and ". " in ln[:4]])


def test_review_without_a_named_character_has_no_model_sheet_text(film_with_shots):
    _character(film_with_shots)  # exists, but the shot never names it
    _take(film_with_shots, seconds=2.0)
    rev = FakeReviewer(REPLY)
    check_clip(film_with_shots, "S01", reviewer=rev)
    prompt = rev.calls[0][1]
    assert "CHARACTER MODEL SHEETS" not in prompt and "identity drift even when" not in prompt
    assert "except a character that differs from its model sheet" in prompt


@pytest.mark.ffmpeg
def test_landscape_clip_passes_shape_in_16_9_film(tmp_path):
    from story_shorts.check_clip import local_checks

    clip = make_clip(tmp_path / "w.mp4", size=(320, 180), seconds=6.0)
    wide, _ = local_checks(clip, 6.0, aspect="16:9")
    tall, _ = local_checks(clip, 6.0, aspect="9:16")
    assert [f for f in wide if f.category == "shape"] == []
    bad = [f for f in tall if f.category == "shape"]
    assert [f.severity for f in bad] == ["high"] and "not 9:16 (320x180)" in bad[0].text


@pytest.mark.ffmpeg
def test_short_trimmed_take_is_a_high_length_flag(tmp_path):
    """A Blender take is trimmed to the clay's real length, so being short means Omni returned too little."""
    from story_shorts.check_clip import local_checks

    short = make_clip(tmp_path / "s.mp4", seconds=4.0)
    flags, _ = local_checks(short, 4.5, trimmed=True)
    length = [f for f in flags if f.category == "length"]
    assert [f.severity for f in length] == ["high"] and "4.5" in length[0].text
    loose, _ = local_checks(short, 4.5)  # an untrimmed take is allowed 0.6 s either way
    assert [f for f in loose if f.category == "length"] == []
    whole, _ = local_checks(make_clip(tmp_path / "w.mp4", seconds=4.5), 4.5, trimmed=True)
    assert [f for f in whole if f.category == "length"] == []


@pytest.mark.ffmpeg
def test_blender_take_is_compared_with_its_clay(film):
    """Only a Blender take is measured against its clay: a restyle that kept the layout raises nothing, one that
    redrew it is a high layout flag."""
    from test_clay_compare import _encode, _scene
    from test_shot import _blender_film, _fake_clay

    root = film
    _blender_film(root, attach=[])
    p = _fake_clay(root, real_s=4.0, padded_s=4, clip=False)
    _encode(p.mp4, _scene(1))
    f = root / "04_prompts" / "S04.md"
    for take, scene in (("T01", 1), ("T02", 7)):
        f.write_text(f.read_text(encoding="utf-8").rstrip("\n") + f"\n| {take} | 360p |  | api |\n", encoding="utf-8")
        _encode(root / "05_generations" / f"S04_{take}_360p.mp4", _scene(scene))
    check_clip(root, "S04", local_only=True)
    assert [x for x in _flags(root, "S04_T01") if x["category"] in ("layout", "timing")] == []
    layout = [x for x in _flags(root, "S04_T02") if x["category"] == "layout"]
    assert [x["severity"] for x in layout] == ["high"]


@pytest.mark.ffmpeg
def test_frames_route_take_gets_no_clay_comparison(film_with_shots):
    """The clay comparison is for Blender takes only: a frames-route take never gets a layout or timing flag."""
    _take(film_with_shots)
    check_clip(film_with_shots, "S01", local_only=True)
    assert [x for x in _flags(film_with_shots) if x["category"] in ("layout", "timing")] == []
    local = json.loads((film_with_shots / "qc" / "clips" / "S01_T01.json").read_text(encoding="utf-8"))["local"]
    assert "clay_edge_corr_mean" not in local
