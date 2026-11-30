import json

import pytest
from PIL import Image

from story_shorts.backends import omni_api
from story_shorts.backends.omni_api import OmniAPI

PRICES = {"omni_in_per_token": 0, "omni_out_per_token": 0, "omni_think_per_token": 0}


class _Reply:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b"{}"


@pytest.fixture
def bodies(monkeypatch):
    sent = []

    def fake_urlopen(req, timeout=None):
        sent.append(json.loads(req.data))
        return _Reply()

    monkeypatch.setattr(omni_api.urllib.request, "urlopen", fake_urlopen)
    return sent


def test_generate_body_uses_aspect(bodies, tmp_path):
    img = tmp_path / "a.png"
    Image.new("RGB", (8, 8)).save(img)
    OmniAPI("k", "m", PRICES, aspect="16:9").generate("p", [img], "", "720p", 5, tmp_path / "o.mp4")
    assert bodies[0]["response_format"]["aspect_ratio"] == "16:9"


def test_edit_body_uses_aspect_and_default_is_vertical(bodies, tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    OmniAPI("k", "m", PRICES, aspect="16:9").edit(clip, "i", "720p", tmp_path / "o.mp4")
    OmniAPI("k", "m", PRICES).edit(clip, "i", "720p", tmp_path / "o.mp4")
    assert [b["response_format"]["aspect_ratio"] for b in bodies] == ["16:9", "9:16"]


def _refs(tmp_path, n, size=(8, 8)):
    paths = []
    for i in range(n):
        p = tmp_path / f"r{i}.png"
        Image.new("RGB", size, (i * 30, 0, 0)).save(p)
        paths.append(p)
    return paths


def test_edit_body_order(bodies, tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    OmniAPI("k", "m", PRICES).edit(clip, "restyle", "360p", tmp_path / "o.mp4", refs=_refs(tmp_path, 2))
    items = bodies[0]["input"]
    assert [i["type"] for i in items] == ["video", "image", "image", "text"]
    assert items[0]["mime_type"] == "video/mp4" and items[1]["mime_type"] == "image/jpeg"
    assert items[3]["text"] == "restyle"
    assert "generation_config" not in bodies[0] and "duration" not in bodies[0]["response_format"]


def test_edit_refs_downscaled(bodies, tmp_path):
    import base64
    import io

    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    OmniAPI("k", "m", PRICES).edit(clip, "i", "360p", tmp_path / "o.mp4", refs=_refs(tmp_path, 1, (3000, 2000)))
    with Image.open(io.BytesIO(base64.b64decode(bodies[0]["input"][1]["data"]))) as im:
        assert im.format == "JPEG" and max(im.size) <= 1536


def test_edit_duration_and_task(bodies, tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    OmniAPI("k", "m", PRICES).edit(clip, "i", "360p", tmp_path / "o.mp4", duration_s=5, task="edit")
    assert bodies[0]["response_format"]["duration"] == "5s"
    assert bodies[0]["generation_config"] == {"video_config": {"task": "edit"}}


def test_edit_rejects_7_refs(bodies, tmp_path):
    from story_shorts.project import ProjectError

    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    with pytest.raises(ProjectError):
        OmniAPI("k", "m", PRICES).edit(clip, "i", "360p", tmp_path / "o.mp4", refs=_refs(tmp_path, 7))
    assert bodies == []


def test_generate_rejects_7_images(bodies, tmp_path):
    from story_shorts.project import ProjectError

    with pytest.raises(ProjectError, match="at most 6"):
        OmniAPI("k", "m", PRICES).generate("p", _refs(tmp_path, 7), "", "360p", 5, tmp_path / "o.mp4")
    assert bodies == []


def _sides(body):
    import base64
    import io

    out = []
    for item in body["input"]:
        if item["type"] == "image":
            with Image.open(io.BytesIO(base64.b64decode(item["data"]))) as im:
                out.append(max(im.size))
    return out


def test_generate_downscales_references_not_frames(bodies, tmp_path):
    from story_shorts.backends import ROLES_R2V, frame_roles

    images = _refs(tmp_path, 3, (3000, 2000))
    OmniAPI("k", "m", PRICES).generate("p", images, frame_roles(2, 1), "360p", 5, tmp_path / "o.mp4")
    assert _sides(bodies[0]) == [3000, 3000, 1536]  # start and end frames whole, the reference fitted to 1536
    OmniAPI("k", "m", PRICES).generate("p", images, frame_roles(1, 2), "360p", 5, tmp_path / "o.mp4")
    assert _sides(bodies[1]) == [3000, 1536, 1536]
    OmniAPI("k", "m", PRICES).generate("p", images, ROLES_R2V, "360p", 5, tmp_path / "o.mp4")
    assert _sides(bodies[2]) == [1536, 1536, 1536]  # ingredients: every image is a reference
