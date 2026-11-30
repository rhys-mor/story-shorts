from pathlib import Path

from story_shorts.spend import record


def record_many(root: str, n: int) -> None:
    for i in range(n):
        record(Path(root), "shot", f"item {i}", 0.01, detail="x" * 200)
