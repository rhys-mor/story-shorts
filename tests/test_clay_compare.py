import subprocess

import pytest

from story_shorts.clay_compare import clay_drift

pytestmark = pytest.mark.ffmpeg
W, H, N = 180, 320, 96  # 4 s at 24 fps


def _encode(path, frames):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", "24",
           "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    r = subprocess.run(cmd, input=b"".join(f.tobytes() for f in frames), capture_output=True)
    assert r.returncode == 0, r.stderr[-300:]
    return path


def _scene(seed, delay=0):
    """Shapes moving with a surging speed (so the motion curve has a clear shape), `delay` frames of held start."""
    import cv2
    import numpy as np
    rng = np.random.default_rng(seed)
    shapes = [(rng.integers(30, 150), rng.integers(40, 280), rng.integers(10, 30), rng.integers(10, 30))
              for _ in range(4)]
    out = []
    for i in range(N):
        t = max(0, i - delay)
        pos = t + 12 * np.sin(t / 7.0) + 20 * (np.sin(t / 15.0) ** 2)  # surges: speed changes through the clip
        f = np.full((H, W, 3), 40, np.uint8)
        for k, (x, y, w, h) in enumerate(shapes):
            cx = int((x + pos * (1 + k)) % (W - w))
            cy = int((y + pos * 0.5 * (k + 1)) % (H - h))
            cv2.rectangle(f, (cx, cy), (cx + w, cy + h), (60 + 50 * k, 200 - 40 * k, 120 + 30 * k), -1)
        out.append(f)
    return out


def test_same_clip_corr_high(tmp_path):
    a = _encode(tmp_path / "a.mp4", _scene(1))
    d = clay_drift(a, a, 4.0)
    assert d["mean_edge_corr"] >= 0.9 and min(d["edge_corr"]) >= 0.9
    assert d["offset_s"] == 0 and len(d["edge_corr"]) == 8


def test_shifted_clip_offset(tmp_path):
    clay = _encode(tmp_path / "c.mp4", _scene(1))
    late = _encode(tmp_path / "l.mp4", _scene(1, delay=6))  # 0.25 s later
    assert abs(clay_drift(late, clay, 4.0)["offset_s"] - 0.25) <= 0.05
    assert abs(clay_drift(clay, late, 4.0)["offset_s"] + 0.25) <= 0.05


def test_unrelated_clip_flags_high(tmp_path):
    from story_shorts.check_clip import EDGE_CORR_HIGH, EDGE_CORR_MEDIUM, layout_timing_flags

    clay = _encode(tmp_path / "c.mp4", _scene(1))
    other = _encode(tmp_path / "o.mp4", _scene(7))
    d = clay_drift(other, clay, 4.0)
    assert d["mean_edge_corr"] < EDGE_CORR_HIGH < EDGE_CORR_MEDIUM
    assert [(f.category, f.severity) for f in layout_timing_flags(d)] == [("layout", "high")]
    same = clay_drift(clay, clay, 4.0)
    assert layout_timing_flags(same) == []
    f = layout_timing_flags({"edge_corr": [1.0], "mean_edge_corr": 1.0, "offset_s": 0.4})
    assert [x.category for x in f] == ["timing"]


def _still_noisy(seed, noise):
    import numpy as np
    rng = np.random.default_rng(seed)
    base = _scene(1)[40].astype(np.int16)
    return [np.clip(base + (rng.normal(0, noise, base.shape) if noise else 0), 0, 255).astype(np.uint8)
            for _ in range(N)]


def test_static_clay_against_noisy_static_take_has_no_offset(tmp_path):
    from story_shorts.check_clip import layout_timing_flags

    clay = _encode(tmp_path / "c.mp4", _still_noisy(1, 0))
    take = _encode(tmp_path / "t.mp4", _still_noisy(2, 6))
    d = clay_drift(take, clay, 4.0)
    assert d["offset_s"] == 0
    assert [f for f in layout_timing_flags(d) if f.category == "timing"] == []


def test_black_head_on_both_sides_does_not_lower_the_mean(tmp_path):
    import numpy as np

    plain = _scene(1)[:72]
    black = [np.zeros_like(plain[0])] * 24
    clay = _encode(tmp_path / "c.mp4", plain)
    d0 = clay_drift(clay, clay, 3.0)
    headed = _encode(tmp_path / "h.mp4", black + plain)
    d1 = clay_drift(headed, headed, 4.0)
    assert len(d1["edge_corr"]) == len(d0["edge_corr"])  # the two black samples are skipped
    assert d1["mean_edge_corr"] >= d0["mean_edge_corr"] - 0.02


def test_all_blank_gives_no_layout_judgement(tmp_path):
    import numpy as np
    from story_shorts.check_clip import layout_timing_flags

    black = _encode(tmp_path / "b.mp4", [np.zeros((H, W, 3), np.uint8)] * N)
    d = clay_drift(black, black, 4.0)
    assert d["edge_corr"] == [] and d["mean_edge_corr"] is None
    assert layout_timing_flags(d) == []
