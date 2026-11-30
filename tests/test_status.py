import pytest

from story_shorts.cli import main
from story_shorts.project import ProjectError
from story_shorts import __version__
from story_shorts.status import STAGES, current, next_action, parse_production, table_matches

HEADER = (
    "# Production: T\n\nStarted with story-shorts 0.1.0.\n\n"
    "| # | Stage | Location | Status | Date | Notes |\n|---|---|---|---|---|---|\n"
)


def _text(*rows):
    return HEADER + "\n".join(rows) + "\n\n## Decisions\n"


def test_template_has_14_stages(film):
    prod = parse_production((film / "production.md").read_text(encoding="utf-8"))
    assert [r.stage for r in prod.rows] == list(range(14))
    assert [(r.stage, r.name) for r in prod.rows] == STAGES
    assert all(r.status == "todo" for r in prod.rows)


def test_current_skips_approved():
    prod = parse_production(_text(
        "| 0 | Setup | | approved | | |",
        "| 1 | Brief | | doing | | |",
        "| 2 | Look and voice lock | | todo | | |",
    ))
    assert current(prod).stage == 1
    assert next_action(prod) == "Stage 1 Brief: doing"


def test_all_approved():
    prod = parse_production(_text("| 0 | Setup | | approved | | |"))
    assert current(prod) is None
    assert next_action(prod) == "All stages approved."


def test_location_rows():
    prod = parse_production(_text("| 9 | Blocking and clay | meadow | doing | | |"))
    assert next_action(prod) == "Stage 9 Blocking and clay (meadow): doing"


@pytest.mark.parametrize("text", [
    "no table here",
    _text("| 0 | Setup | | todo | |"),
    _text("| x | Setup | | todo | | |"),
])
def test_malformed_table_raises(text):
    with pytest.raises(ProjectError, match="could not read the stage table"):
        parse_production(text)


def test_unknown_status_raises():
    with pytest.raises(ProjectError, match="done.*todo, doing, approved"):
        parse_production(_text("| 0 | Setup | | done | | |"))


def test_status_prints(film, monkeypatch, capsys):
    monkeypatch.chdir(film)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "Film: Test Film" in out
    assert "Stage 0 Setup: todo" in out
    assert "Approved: 0 of 14 stages" in out
    assert "installed is" not in out


def test_status_outside_project(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["status"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: no story-shorts.toml found") and "Traceback" not in err


OLDER = ("production.md has the stage table of an older story-shorts. Ask the director to move it to the "
         'new stages (see "Older films" in the director skill).')


def _old_table(film):
    old = ["Setup", "Brief", "Look and voice lock", "Script", "Shot list", "References",
           "Locations and floor plans", "Storyboard panels", "Start and end frames", "Prompts", "Takes",
           "Rough cut", "Assemble and export"]
    rows = [f"| {i} | {n} | | todo | | |" for i, n in enumerate(old)]
    (film / "production.md").write_text(_text(*rows), encoding="utf-8")


def test_old_table_detected(film, monkeypatch, capsys):
    _old_table(film)
    prod = parse_production((film / "production.md").read_text(encoding="utf-8"))
    assert not table_matches(prod)
    monkeypatch.chdir(film)
    assert main(["status"]) == 0
    assert OLDER in capsys.readouterr().out


def test_new_table_matches(film, monkeypatch, capsys):
    prod = parse_production((film / "production.md").read_text(encoding="utf-8"))
    assert table_matches(prod)
    monkeypatch.chdir(film)
    main(["status"])
    assert "older story-shorts" not in capsys.readouterr().out


def test_table_matches_allows_location_rows():
    rows = [f"| {n} | {name} | | todo | | |" for n, name in STAGES[:9]]
    rows += [f"| 9 | Blocking and clay | {loc} | todo | | |" for loc in ("attic", "exterior")]
    rows += [f"| {n} | {name} | | todo | | |" for n, name in STAGES[10:]]
    assert table_matches(parse_production(_text(*rows)))
    assert not table_matches(parse_production(_text(*rows[:5])))  # a stage is missing


def test_doctor_checks_stage_table(film, monkeypatch):
    from story_shorts.doctor import run_checks
    name = f"stage table matches story-shorts {__version__}"
    check = next(c for c in run_checks(film) if c.name == name)
    assert check.ok
    _old_table(film)
    check = next(c for c in run_checks(film) if c.name == name)
    assert not check.ok and 'Older films' in check.fix


def test_status_version_warning(film, monkeypatch, capsys):
    import re
    p = film / "production.md"
    p.write_text(re.sub(r"Started with story-shorts \S+\.", "Started with story-shorts 0.0.1.",
                        p.read_text(encoding="utf-8")), encoding="utf-8")
    monkeypatch.chdir(film)
    assert main(["status"]) == 0
    assert "This film started with story-shorts 0.0.1; installed is" in capsys.readouterr().out
