"""`story-shorts init`: write a project folder from the packaged template."""
import json
from importlib.resources import files
from pathlib import Path

from story_shorts import __version__
from story_shorts.project import CONFIG_NAME, ProjectError, _slugify

_TEXT_SUFFIXES = (".md", ".toml", ".txt")


def _walk(node, prefix=""):
    for child in sorted(node.iterdir(), key=lambda p: p.name):
        if child.name == "__pycache__":
            continue
        rel = prefix + child.name
        if child.is_dir():
            yield from _walk(child, rel + "/")
        else:
            yield rel, child


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _substitute(text: str, subs: dict) -> str:
    for k, v in subs.items():
        text = text.replace("{{" + k + "}}", v)
    return text


def _copy_tree(src, dest: Path, subs: dict, written: list) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for rel, node in _walk(src):
        parts = rel.split("/")
        name = parts[-1]
        if name == ".gitkeep":
            dest.joinpath(*parts[:-1]).mkdir(parents=True, exist_ok=True)
            continue
        if name.startswith("dot."):
            name = name[3:]
        out_rel = parts[:-1] + [name]
        target = dest.joinpath(*out_rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(_TEXT_SUFFIXES):
            text_subs = subs
            if name.endswith(".toml"):  # the title lands in a TOML string: quote and escape it
                text_subs = {**subs, "title": json.dumps(subs["title"], ensure_ascii=False)}
            _write(target, _substitute(node.read_text(encoding="utf-8"), text_subs))
        else:
            target.write_bytes(node.read_bytes())
        written.append(target)


def init_project(
    target: Path,
    with_example: bool = False,
    title: str | None = None,
) -> list[Path]:
    target = Path(target)
    if (target / CONFIG_NAME).exists():
        raise ProjectError(f"{target} is already a story-shorts project")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ProjectError(f"{target} is not empty")
    title = " ".join((title or target.resolve().name).split())
    subs = {"title": title, "slug": _slugify(title), "version": __version__}
    written: list[Path] = []
    templates = files("story_shorts") / "templates"
    _copy_tree(templates / "project", target, subs, written)
    if with_example:
        _copy_tree(templates / "example", target, subs, written)
    return written


def register(sub) -> None:
    p = sub.add_parser("init", help="Create a new film project folder.")
    p.add_argument("dir", help="folder to create (must be empty or new)")
    p.add_argument("--with-example", action="store_true", help="also copy the example film")
    p.add_argument("--title", default=None, help="film title (default: the folder name)")


def run(args) -> int:
    target = Path(args.dir)
    init_project(target, args.with_example, args.title)
    print(f"Created {target}.")
    print("Next: open it in Claude Code and ask it to start the film.")
    return 0
