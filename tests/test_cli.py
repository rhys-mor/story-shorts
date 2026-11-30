import io
import sys

import pytest

from story_shorts import __version__
from story_shorts.cli import main
from story_shorts.project import force_utf8


def test_version_flag(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"story-shorts {__version__}"


def test_unknown_command_exits_2():
    with pytest.raises(SystemExit) as e:
        main(["nope"])
    assert e.value.code == 2


def test_force_utf8_prints_check_mark_on_cp1252(monkeypatch):
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    force_utf8()
    print("✓")
    sys.stdout.flush()
    assert raw.getvalue().decode("utf-8").strip() == "✓"
