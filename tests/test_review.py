import json

import pytest

from story_shorts.review import Flag, write_report, jpeg, stills


def test_write_report_files(tmp_path):
    md = write_report(tmp_path, "clips", "S01_T01",
                      [Flag("jump", "high", "sudden jump at 1.0s", 1.0), Flag("audio", "low", "quiet")],
                      {"clip": "x.mp4", "notes": ["a note"]})
    assert md == tmp_path / "qc" / "clips" / "S01_T01.md"
    data = json.loads((tmp_path / "qc" / "clips" / "S01_T01.json").read_text(encoding="utf-8"))
    assert data["clip"] == "x.mp4" and data["flags"][0]["category"] == "jump" and data["flags"][0]["at"] == 1.0
    text = md.read_text(encoding="utf-8")
    assert "**HIGH**" in text and "a note" in text and text.index("HIGH") < text.index("LOW")


@pytest.mark.ffmpeg
def test_stills_and_jpeg(tmp_path, make_clip):
    clip = make_clip(tmp_path / "c.mp4", seconds=2.0)
    out = stills(clip)
    assert [t for t, _ in out] == [0.0, 0.5, 1.0, 1.5, 1.95]
    assert all(b[:2] == b"\xff\xd8" for _, b in out)
    png = tmp_path / "p.png"
    from PIL import Image
    Image.new("RGB", (900, 1600)).save(png)
    from PIL import Image as I
    import io
    assert max(I.open(io.BytesIO(jpeg(png, 768))).size) == 768


def test_mime_sniffs_jpeg_and_audio():
    from story_shorts.review import _mime

    assert _mime(b"\xff\xd8\xff\xe0abc") == "image/jpeg"
    assert _mime(b"ID3\x04") == "audio/mp3"
