import pytest

from story_shorts.project import ProjectError
from story_shorts.variables import expand, read_md_section, resolve_variables


def _char(project, body):
    d = project / "02_references" / "characters" / "mira"
    d.mkdir(parents=True)
    (d / "character.md").write_text(body, encoding="utf-8")


def test_read_md_section_and_expand(project):
    _char(project, "# Mira\n\n## Locked description\n\n> A small fox\n> with a red scarf.\n\n## Other\n\n> nope\n")
    ref = "@02_references/characters/mira/character.md#Locked description"
    assert read_md_section(project, ref) == "A small fox with a red scarf."
    v = resolve_variables(project, {"MIRA": ref, "PLAIN": "x"})
    assert v == {"MIRA": "A small fox with a red scarf.", "PLAIN": "x"}
    assert expand("{MIRA} and {PLAIN} {UNKNOWN}", v) == "A small fox with a red scarf. and x {UNKNOWN}"


def test_read_md_section_errors(project):
    _char(project, "## Locked description\n\n> <fill me in>\n\n## Empty\n")
    base = "@02_references/characters/mira/character.md#"
    with pytest.raises(ProjectError, match="placeholder"):
        read_md_section(project, base + "Locked description")
    with pytest.raises(ProjectError, match="No quoted text"):
        read_md_section(project, base + "Empty")
