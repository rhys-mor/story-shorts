import hashlib
import json

import pytest
from PIL import Image

from story_shorts.approvals import FRAMES, approve, is_approved
from story_shorts.cli import main
from story_shorts.project import ProjectError


def _frames(film, *, with_image=True):
    out = film / "03_frames" / "S01_start.png"
    if with_image:
        Image.new("RGB", (90, 160), (5, 6, 7)).save(out)
    (film / FRAMES).write_text(json.dumps({"note": "café", "jobs": [
        {"id": "S01_start", "out": "03_frames/S01_start.png", "prompt": "the porch"},
        {"id": "S02_start", "out": "03_frames/S02_start.png", "prompt": "the gate"}]}), encoding="utf-8")
    return out


def test_approve_frame(film):
    img = _frames(film)
    assert "S01_start" in approve(film, "S01_start")
    raw = (film / FRAMES).read_bytes()
    data = json.loads(raw)
    job = data["jobs"][0]
    assert job["status"] == "approved"
    assert job["approved_hash"] == hashlib.sha256(img.read_bytes()).hexdigest()
    assert "status" not in data["jobs"][1] and data["note"] == "café"
    assert b"\r\n" not in raw and "café".encode("utf-8") in raw
    assert is_approved(job, film)
    Image.new("RGB", (90, 160), (9, 9, 9)).save(img)
    assert not is_approved(job, film)  # the image changed after approval


def test_approve_frame_needs_the_image(film):
    _frames(film, with_image=False)
    with pytest.raises(ProjectError, match="03_frames/S01_start.png"):
        approve(film, "S01_start")


def test_approve_unknown_id_raises(film):
    _frames(film)
    with pytest.raises(ProjectError, match="S01_start, S02_start"):
        approve(film, "P9")


def test_approve_clay_needs_a_render(film):
    with pytest.raises(ProjectError, match="S04 has no clay yet; run story-shorts clay S04"):
        approve(film, "S04:clay")


def test_approve_cli(film, monkeypatch, capsys):
    _frames(film)
    monkeypatch.chdir(film)
    assert main(["approve", "S01_start"]) == 0
    assert "approved S01_start" in capsys.readouterr().out
    assert main(["approve", "P7"]) == 2
