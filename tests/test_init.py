import pytest

from story_shorts.cli import main
from story_shorts.init import init_project
from story_shorts.project import ProjectError, find_root, load_config


def test_init_writes_project_only(tmp_path):
    init_project(tmp_path / "film", title="The Lantern")
    f = tmp_path / "film"
    for p in ["story-shorts.toml", "production.md", "CLAUDE.md", ".env.example", ".gitignore",
              "03_blender/standins", "03_blender/sets", "03_blender/shots", "02_references/settings", "05_generations",
              "qc/standins", "qc/clips", "qc/cuts"]:
        assert (f / p).exists(), p
    for p in [".claude", ".agents", ".opencode", ".codex", "AGENTS.md", ".story-shorts/manifest.json"]:
        assert not (f / p).exists(), p
    assert "@AGENTS.md" not in (f / "CLAUDE.md").read_text(encoding="utf-8")
    assert not list(f.rglob(".gitkeep"))
    assert not list(f.rglob("dot.*"))


def test_title_substituted(tmp_path):
    init_project(tmp_path / "film", title="The Lantern")
    cfg = load_config(tmp_path / "film")
    assert cfg.title == "The Lantern" and cfg.slug == "the-lantern"
    assert "The Lantern" in (tmp_path / "film/production.md").read_text(encoding="utf-8")
    assert "{{" not in (tmp_path / "film/story-shorts.toml").read_text(encoding="utf-8")


def test_title_defaults_to_folder_name(tmp_path):
    init_project(tmp_path / "Night Owl")
    assert load_config(tmp_path / "Night Owl").title == "Night Owl"


def test_refuses_existing_project(tmp_path):
    init_project(tmp_path / "film")
    with pytest.raises(ProjectError, match="already a story-shorts project"):
        init_project(tmp_path / "film")


def test_refuses_non_empty_dir(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "stray.txt").write_text("hi")
    with pytest.raises(ProjectError, match="not empty"):
        init_project(tmp_path / "x")


def test_init_path_with_space_and_unicode(tmp_path):
    target = tmp_path / "My Films" / "ショート"
    init_project(target)
    assert find_root(target / "qc" / "clips") == target.resolve()


def test_cli_init(tmp_path, capsys):
    target = tmp_path / "cli film"
    assert main(["init", str(target), "--title", "CLI"]) == 0
    assert (target / "story-shorts.toml").exists()
    assert not (target / ".claude").exists()
    assert main(["init", str(target)]) == 2
    assert "already a story-shorts project" in capsys.readouterr().err
    with pytest.raises(SystemExit):  # --harness is gone
        main(["init", str(tmp_path / "z"), "--harness", "claude"])


def test_film_fixture(film):
    assert (film / ".env").exists() and load_config(film).title == "Test Film"


def test_title_with_quote_and_backslash_round_trips(tmp_path):
    title = 'My "Film" \\ Two'
    init_project(tmp_path / "film", title=title)
    assert load_config(tmp_path / "film").title == title
    assert title in (tmp_path / "film/production.md").read_text(encoding="utf-8")


def test_title_newline_becomes_space(tmp_path):
    init_project(tmp_path / "film", title='Line "one"\nline two')
    assert load_config(tmp_path / "film").title == 'Line "one" line two'
    assert "\nline two" not in (tmp_path / "film/production.md").read_text(encoding="utf-8")
