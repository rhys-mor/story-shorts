"""Test helpers importable as `from helpers import make_clip`."""
import subprocess
from pathlib import Path


def make_clip(path, seconds=2.0, size=(180, 320), freeze_tail=0.0, audio=True) -> Path:
    """A small synthetic mp4: testsrc2 at 24 fps, optional 440 Hz sine, optional frozen last frame."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=24:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds + freeze_tail}"]
    if freeze_tail:
        cmd += ["-vf", f"tpad=stop_mode=clone:stop_duration={freeze_tail}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-ar", "48000"]
    cmd += [str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-500:])
    return path
