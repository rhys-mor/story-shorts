"""The plugin's skills and agents: frontmatter, preloads, ownership, no personal content."""
import re
from pathlib import Path

from conftest import PLUGIN

SKILLS = PLUGIN / "skills"
AGENTS = PLUGIN / "agents"
CREW = ["art-designer", "camera", "layout", "editor", "reviewer"]
SKILL_DIRS = ["art-designer", "camera", "composition", "director", "editor", "layout", "reviewer",
              "scenario-blender-animation", "scenario-blender-expert", "scenario-blender-lighting-rendering",
              "storycraft", "transitions"]
# Generic signs of one person's machine. Personal words (names, details of your own films) go one per line in
# tests/personal-words.txt, which git ignores, so the list itself never reaches the repository.
FORBIDDEN = ["c:/users", "c:" + chr(92) + "users", "downloads/gflow-cli"]
PERSONAL_WORDS = Path(__file__).with_name("personal-words.txt")
if PERSONAL_WORDS.is_file():
    FORBIDDEN += [w.strip().lower() for w in PERSONAL_WORDS.read_text(encoding="utf-8").splitlines()
                  if w.strip() and not w.strip().startswith("#")]
# (path relative to the plugin, word): vendored third-party files where a generic word is harmless
ALLOWED = set()


def split(path):
    """(frontmatter dict, body) of a Markdown file with a --- block."""
    lines = path.read_text(encoding="utf-8").split("\n")
    assert lines[0] == "---", f"{path} must start with a --- frontmatter block"
    end = lines.index("---", 1)
    meta = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        assert sep, f"bad frontmatter line {line!r} in {path}"
        meta[key.strip()] = value.strip()
    return meta, "\n".join(lines[end + 1:])


def agent(name):
    return split(AGENTS / f"{name}.md")


def test_skill_frontmatter():
    paths = sorted(SKILLS.glob("*/SKILL.md"))
    assert [p.parent.name for p in paths] == SKILL_DIRS
    assert sorted(p.name for p in SKILLS.iterdir() if p.is_dir()) == SKILL_DIRS
    for path in paths:
        meta, body = split(path)
        assert meta["name"] == path.parent.name, path
        assert re.fullmatch(r"[a-z0-9-]{1,64}", meta["name"]), path
        assert 1 <= len(meta["description"]) <= 1024, path
        assert len(body.splitlines()) < 500, path


def test_agents_preload_existing_skills():
    for name in CREW:
        meta, _ = agent(name)
        assert meta["name"] == name
        entries = [e.strip() for e in meta["skills"].strip("[]").split(",")]
        assert entries
        for entry in entries:
            skill = entry.removeprefix("story-shorts:")
            assert (SKILLS / skill / "SKILL.md").is_file(), f"{name} preloads missing skill {entry}"


def test_reviewer_cannot_edit():
    tools = [t.strip() for t in agent("reviewer")[0]["tools"].split(",")]
    assert "Edit" not in tools and "Write" not in tools


def crew_table():
    """agent name -> set of paths, from the director's crew table."""
    rows = {}
    for line in (SKILLS / "director" / "SKILL.md").read_text(encoding="utf-8").splitlines():
        m = re.match(r"\| `story-shorts:([\w-]+)` \| ([^|]+)\|", line)
        if m:
            rows[m.group(1)] = set(re.findall(r"`([^`]*/[^`]*)`", m.group(2)))
    return rows


def test_crew_table_matches_agents():
    table = crew_table()
    assert sorted(table) == sorted(CREW)
    for name in CREW:
        _, body = agent(name)
        bullets = set(re.findall(r"^- `([^`]+)`$", body, re.M))
        assert bullets == table[name], name


def test_no_personal_content_in_plugin():
    """Every text file, whatever its extension (or none: bin/story-shorts, hooks/session-start); a file with a
    NUL byte in its first 8 KB is binary and skipped."""
    hits, scanned = [], set()
    for path in PLUGIN.rglob("*"):
        rel = path.relative_to(PLUGIN)
        if not path.is_file() or {"__pycache__", ".venv"} & set(rel.parts):
            continue
        if rel.parts[:2] == ("evals", "results"):  # git-ignored local run output
            continue
        data = path.read_bytes()
        if b"\0" in data[:8192]:
            continue
        scanned.add(rel.as_posix())
        text = data.decode("utf-8", errors="replace").lower()
        hits += [(rel.as_posix(), w) for w in FORBIDDEN if w in text and (rel.as_posix(), w) not in ALLOWED]
    assert {"bin/story-shorts", "hooks/session-start", "uv.lock"} <= scanned
    assert hits == []


def test_long_references_have_contents():
    for path in sorted(SKILLS.glob("*/references/*.md")):
        if path.parent.parent.name.startswith("scenario-blender-"):
            continue  # vendored unchanged from scenario-labs/skills (MIT)
        text = path.read_text(encoding="utf-8")
        if len(text.splitlines()) > 100:
            assert re.search(r"^#{2,3} Contents\s*$", text, re.M), f"{path.name} needs a contents section"


def test_no_personal_content_in_root_readme():
    readme = PLUGIN.parent.parent / "README.md"
    assert readme.is_file() and readme.stat().st_size > 0
    text = readme.read_text(encoding="utf-8").lower()
    assert [w for w in FORBIDDEN if w in text] == []
