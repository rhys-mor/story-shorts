from PIL import Image

from story_shorts.characters import is_named, model_sheets, named_characters

CHAR_MD = """# Character: Pip (example)

## Locked description
> Pip, a small round robot with a huge head, a tiny body and stub feet, painted bright orange all over.
"""


def make_character(root, folder, files=("character-sheet.png",), md=CHAR_MD):
    d = root / "02_references" / "characters" / folder
    d.mkdir(parents=True, exist_ok=True)
    for name in files:
        Image.new("RGB", (40, 40), (1, 2, 3)).save(d / name)
    if md is not None:
        (d / "character.md").write_text(md, encoding="utf-8")
    return d


def test_named_by_folder_heading_or_locked_description(project):
    d = make_character(project, "pip_robot")
    assert is_named(project, d, "The pip_robot waves.")
    assert is_named(project, d, "Pip waves.")  # the name in the character.md heading
    assert is_named(project, d, "Pip, a small round robot with a huge head, a tiny body and stub feet, painted bright orange all over. Waves.")
    assert not is_named(project, d, "A tripping hazard on the floor.")  # whole words only


def test_template_folder_and_folders_without_images_are_not_characters(project):
    make_character(project, "_template", md=None)
    make_character(project, "pip_robot", files=())
    assert named_characters(project, "_template pip_robot Pip") == []


def test_model_sheet_prefers_the_pose_sheet(project):
    d = make_character(project, "pip_robot", files=("character-sheet.png", "pose-sheet.png"))
    assert model_sheets(project, "Pip runs.") == [d / "pose-sheet.png"]


def test_model_sheet_falls_back_to_the_character_sheet(project):
    d = make_character(project, "pip_robot")
    assert model_sheets(project, "Pip runs.") == [d / "character-sheet.png"]


def test_model_sheets_skip_unnamed_characters_and_respect_the_limit(project):
    for n in ("aa", "bb", "cc", "dd"):
        make_character(project, n, md=None)
    assert [p.parent.name for p in model_sheets(project, "aa bb cc dd")] == ["aa", "bb", "cc"]
    assert [p.parent.name for p in model_sheets(project, "bb")] == ["bb"]
