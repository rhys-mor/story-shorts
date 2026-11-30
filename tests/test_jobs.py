import json
import time

import pytest
from PIL import Image

from conftest import spend_lines
from fakes import FakeImages
from story_shorts import spend
from story_shorts.backends import image_backend_for
from story_shorts.backends.openrouter import OpenRouterImages
from story_shorts.cli import main
from story_shorts.jobs import load_spec, run_jobs
from story_shorts.project import ProjectError


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)


def write_jobs(root, jobs, rel="02_references/refs.json", **extra):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"jobs": jobs, **extra}), encoding="utf-8")
    return path


def make_png(root, rel, size=(40, 80), color=(10, 20, 30)):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def img_job(jid, **extra):
    return {"id": jid, "out": f"out/{jid}.png", "prompt": f"draw job-{jid}", **extra}


def test_compose_builds_locally(project):
    make_png(project, "a.png")
    make_png(project, "b.png")
    jobs = write_jobs(project, [{"id": "sheet", "out": "sheet.png", "compose": ["a.png", "b.png"]}])
    r = run_jobs(project, jobs)
    assert [x.status for x in r] == ["built"]
    assert (project / "sheet.png").exists()
    assert spend_lines(project) == []


def test_image_job_saves_and_records_spend(project):
    jobs = write_jobs(project, [img_job("a")])
    r = run_jobs(project, jobs, backend=FakeImages())
    assert [x.status for x in r] == ["saved"]
    assert (project / "out/a.png").exists()
    assert spend.total(project) == pytest.approx(0.13)
    assert spend_lines(project)[0]["command"] == "refs"


def test_existing_output_skipped(project):
    jobs = write_jobs(project, [img_job("a")])
    run_jobs(project, jobs, backend=FakeImages())
    fake = FakeImages()
    assert [x.status for x in run_jobs(project, jobs, backend=fake)] == ["skip"]
    assert fake.calls == []
    assert [x.status for x in run_jobs(project, jobs, backend=fake, force=True)] == ["saved"]


def test_missing_ref_fails_and_continues(project):
    jobs = write_jobs(project, [img_job("a", refs=["nope/ref.png"]), img_job("b")])
    r = run_jobs(project, jobs, backend=FakeImages())
    assert [x.status for x in r] == ["fail", "saved"]
    assert "nope/ref.png" in r[0].note


def test_partial_failure_resumes(project, capsys):
    jobs = write_jobs(project, [img_job("a"), img_job("b"), img_job("c")])
    r = run_jobs(project, jobs, backend=FakeImages(fail_on={"job-b"}))
    assert [x.status for x in r] == ["saved", "fail", "saved"]
    assert len(spend_lines(project)) == 2
    assert "FAIL   b" in capsys.readouterr().out
    assert [x.status for x in run_jobs(project, jobs, backend=FakeImages())] == ["skip", "saved", "skip"]


def test_retries_three_times(project):
    jobs = write_jobs(project, [img_job("a")])
    fake = FakeImages(fail_on={"job-a"})
    run_jobs(project, jobs, backend=fake)
    assert len(fake.calls) == 3


def test_refs_cli_exit_code_on_failure(project, monkeypatch):
    write_jobs(project, [img_job("a", refs=["missing.png"]), img_job("b")])
    monkeypatch.chdir(project)
    monkeypatch.setattr("story_shorts.jobs.image_backend_for", lambda model, root: FakeImages())
    assert main(["refs"]) == 1
    assert (project / "out/b.png").exists()
    write_jobs(project, [img_job("b")])
    assert main(["refs"]) == 0


def test_frames_cli_runs_frames_json(project, monkeypatch):
    write_jobs(project, [img_job("f")], rel="03_frames/frames.json")
    monkeypatch.chdir(project)
    monkeypatch.setattr("story_shorts.jobs.image_backend_for", lambda model, root: FakeImages())
    assert main(["frames"]) == 0
    assert spend_lines(project)[0]["command"] == "frames"


def test_dry_run_spends_nothing(project, capsys, monkeypatch):
    (project / ".env").write_text("", encoding="utf-8")  # no key: a dry run must not need one
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    make_png(project, "a.png")
    jobs = write_jobs(project, [
        img_job("a"),
        img_job("b", refs=["out/a.png"]),  # produced by an earlier planned job
        {"id": "sheet", "out": "sheet.png", "compose": ["a.png"]},
    ])
    r = run_jobs(project, jobs, dry_run=True)
    assert [x.status for x in r] == ["planned"] * 3
    assert not (project / "out").exists() and not (project / "sheet.png").exists()
    assert spend_lines(project) == []
    out = capsys.readouterr().out
    assert "Estimate" in out and "US$0.26" in out


def test_variables_from(project):
    (project / "02_references/characters").mkdir(parents=True)
    (project / "02_references/characters/c.md").write_text(
        "## Locked description\n> a girl with a yellow raincoat\n", encoding="utf-8")
    write_jobs(project, [img_job("r")], variables={"HERO": "@02_references/characters/c.md#Locked description"},
               style_suffix="Flat colours.")
    panels = write_jobs(project, [{"id": "p", "out": "p.png", "prompt": "Panel: {HERO} waves."}],
                        rel="01_story/panels.json", variables_from="02_references/refs.json",
                        style_suffix="Own style.")
    fake = FakeImages()
    run_jobs(project, panels, backend=fake)
    assert fake.calls[0][2] == "Panel: a girl with a yellow raincoat waves. Own style."
    assert load_spec(project, panels)["variables"]["HERO"] == "a girl with a yellow raincoat"


def test_variables_from_inherits_style_and_file_variables_win(project):
    write_jobs(project, [], variables={"X": "base", "Y": "base"}, style_suffix="Base style.")
    panels = write_jobs(project, [{"id": "p", "out": "p.png", "prompt": "{X} {Y}"}],
                        rel="p.json", variables_from="02_references/refs.json", variables={"X": "own"})
    fake = FakeImages()
    run_jobs(project, panels, backend=fake)
    assert fake.calls[0][2] == "own base Base style."


def test_style_suffix_appended(project):
    jobs = write_jobs(project, [img_job("a"), img_job("b", use_style=False)], style_suffix="Soft light.")
    fake = FakeImages()
    run_jobs(project, jobs, backend=fake)
    assert fake.calls[0][2] == "draw job-a Soft light."
    assert fake.calls[1][2] == "draw job-b"


def test_model_precedence(project):
    jobs = write_jobs(project, [img_job("a"), img_job("b", model="job-model")], model="file-model")
    fake = FakeImages()
    run_jobs(project, jobs, backend=fake)
    assert [c[0] for c in fake.calls] == ["file-model", "job-model"]
    fake = FakeImages()
    run_jobs(project, jobs, backend=fake, force=True, model="cli-model")
    assert [c[0] for c in fake.calls] == ["cli-model", "job-model"]


def test_only_filters_by_id(project):
    jobs = write_jobs(project, [img_job("S01"), img_job("S02")])
    assert [x.out for x in run_jobs(project, jobs, backend=FakeImages(), only="S02")] == ["out/S02.png"]


def test_openrouter_for_vendor_model(project, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    assert isinstance(image_backend_for("openai/gpt-5.4-image-2", project), OpenRouterImages)


def test_backend_is_lazy(project, monkeypatch):
    (project / ".env").write_text("", encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    make_png(project, "a.png")
    jobs = write_jobs(project, [{"id": "sheet", "out": "sheet.png", "compose": ["a.png"]}])
    assert [x.status for x in run_jobs(project, jobs)] == ["built"]


def test_floorplan_job(project):
    plan = {"room": {"width": 300, "depth": 200},
            "items": [{"kind": "rect", "label": "Bed", "x": 10, "y": 10, "w": 90, "d": 50}]}
    (project / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    jobs = write_jobs(project, [{"id": "plan", "out": "set/plan.png", "floorplan": "plan.json"}])
    r = run_jobs(project, jobs)
    assert [x.status for x in r] == ["built"], r[0].note
    assert "<svg" in (project / "set/plan.svg").read_text(encoding="utf-8")
    assert (project / "set/plan.png").exists()


def test_crop_and_lineup(project):
    im = Image.new("RGB", (200, 300), (230, 230, 230))
    im.paste((200, 30, 30), (60, 80, 140, 260))
    im.save(project / "obj.png")
    jobs = write_jobs(project, [
        {"id": "crop", "out": "crop.png", "crop": {"image": "obj.png", "box": [0, 0, 100, 100]}},
        {"id": "line", "out": "line.png", "lineup": {"items": [{"image": "obj.png", "height_cm": 30}]}},
    ])
    r = run_jobs(project, jobs)
    assert [x.status for x in r] == ["built", "built"], [x.note for x in r]
    assert Image.open(project / "crop.png").size == (100, 100)


def test_missing_key_stops_before_any_work(project, monkeypatch):
    from story_shorts.project import ProjectError

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    make_png(project, "a.png")
    jobs = write_jobs(project, [
        {"id": "sheet", "out": "sheet.png", "compose": ["a.png"]},
        img_job("g"),
        img_job("o", model="openai/some-image"),
    ])
    with pytest.raises(ProjectError, match="OPENROUTER_API_KEY"):
        run_jobs(project, jobs)
    assert not (project / "sheet.png").exists() and not (project / "out").exists()
    assert spend_lines(project) == []


def test_dry_run_prints_estimate_with_no_image_jobs(project, capsys):
    make_png(project, "a.png")
    jobs = write_jobs(project, [{"id": "sheet", "out": "sheet.png", "compose": ["a.png"]}])
    run_jobs(project, jobs, dry_run=True)
    out = capsys.readouterr().out
    assert "Estimate (not a quote):" in out and "Total US$0.00" in out


def test_missing_prompt_fails_job(project):
    jobs = write_jobs(project, [{"id": "a", "out": "out/a.png"}, img_job("b")])
    r = run_jobs(project, jobs, backend=FakeImages())
    assert [x.status for x in r] == ["fail", "saved"]
    assert r[0].note == "no prompt"


@pytest.mark.parametrize("jobs, field", [
    ([{"id": "a", "prompt": "x"}], '"out"'),
    ([{"out": "a.png", "prompt": "x"}], '"id"'),
    ([{"id": 7, "out": "a.png"}], '"id"'),
    (["not a job"], "object"),
    ({"a": {"id": "a", "out": "a.png"}}, "list"),
])
def test_malformed_jobs_are_project_errors(project, monkeypatch, jobs, field):
    path = write_jobs(project, jobs)
    with pytest.raises(ProjectError, match=f"refs.json.*{field}"):
        load_spec(project, path)
    monkeypatch.chdir(project)
    assert main(["refs"]) == 2


def test_bad_variables_from_json_names_the_file(project):
    (project / "base.json").write_text("{not json", encoding="utf-8")
    path = write_jobs(project, [img_job("a")], variables_from="base.json")
    with pytest.raises(ProjectError, match="base.json is not valid JSON"):
        load_spec(project, path)
    (project / "base.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ProjectError, match="base.json"):
        load_spec(project, path)


def test_jobs_file_that_is_not_an_object(project):
    (project / "list.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ProjectError, match="list.json"):
        load_spec(project, project / "list.json")


class _AspectRecorder:
    def __init__(self):
        self.aspects = []

    def generate(self, model, refs, prompt, aspect, size):
        import io

        self.aspects.append(aspect)
        buf = io.BytesIO()
        Image.new("RGB", (90, 160)).save(buf, "PNG")
        return buf.getvalue(), 0.13


@pytest.mark.parametrize("rel", ["02_references/refs.json", "03_frames/frames.json"])
def test_job_without_aspect_follows_the_films_aspect(project, rel):
    cfg = project / "story-shorts.toml"
    cfg.write_text(cfg.read_text(encoding="utf-8") + 'aspect = "16:9"\n', encoding="utf-8")
    jobs = write_jobs(project, [img_job("a"), img_job("b", aspect="1:1")], rel=rel)
    rec = _AspectRecorder()
    run_jobs(project, jobs, backend=rec)
    assert rec.aspects == ["16:9", "1:1"]


# M4: an image that was billed but could not be saved is still logged; no sleep after the last attempt

class _BadImage:
    def generate(self, model, refs, prompt, aspect, size):
        return b"not an image", 0.13


def test_billed_image_that_cannot_be_saved_is_logged(project, capsys):
    jobs = write_jobs(project, [img_job("a")])
    (r,) = run_jobs(project, jobs, backend=_BadImage())
    assert r.status == "fail" and not (project / "out/a.png").exists()
    (line,) = spend_lines(project)
    assert line["item"] == "a" and line["usd"] == pytest.approx(0.13) and "not saved" in line["detail"]


def test_no_sleep_after_the_last_attempt(project, monkeypatch):
    slept = []
    monkeypatch.setattr(time, "sleep", slept.append)
    jobs = write_jobs(project, [img_job("a")])
    run_jobs(project, jobs, backend=FakeImages(fail_on={"job-a"}))
    assert slept == [5, 10]


def make_character(root, folder="pip_robot", name="Pip"):
    d = root / "02_references" / "characters" / folder
    make_png(root, f"02_references/characters/{folder}/character-sheet.png")
    make_png(root, f"02_references/characters/{folder}/pose-sheet.png")
    (d / "character.md").write_text(f"# Character: {name}\n", encoding="utf-8")
    return d


def frame_job(jid, prompt, **extra):
    return {"id": jid, "out": f"03_frames/{jid}.png", "prompt": prompt, **extra}


def run_frames(project, jobs, **kw):
    path = write_jobs(project, jobs, rel="03_frames/frames.json")
    return run_jobs(project, path, backend=kw.pop("backend", FakeImages()), character_refs=True, **kw)


def test_frame_job_naming_a_character_without_its_refs_is_refused(project, capsys):
    make_character(project)
    fake = FakeImages()
    r = run_frames(project, [frame_job("a", "Pip stands on a hill.")], backend=fake)
    assert [x.status for x in r] == ["fail"] and fake.calls == []
    assert spend_lines(project) == [] and not (project / "03_frames/a.png").exists()
    out = capsys.readouterr().out
    assert "pip_robot" in out and "no_character_refs" in out


def test_frame_job_with_a_reference_of_the_character_runs(project):
    make_character(project)
    fake = FakeImages()
    r = run_frames(project, [frame_job("a", "Pip stands on a hill.",
                                       refs=["02_references/characters/pip_robot/pose-sheet.png"])], backend=fake)
    assert [x.status for x in r] == ["saved"] and len(fake.calls[0].refs) == 1


def test_frame_job_can_opt_out_explicitly(project):
    make_character(project)
    r = run_frames(project, [frame_job("a", "Pip is a tiny silhouette.", no_character_refs=True)])
    assert [x.status for x in r] == ["saved"]


def test_frame_job_not_naming_a_character_is_not_checked(project):
    make_character(project)
    assert [x.status for x in run_frames(project, [frame_job("a", "An empty hill at dawn.")])] == ["saved"]


def test_dry_run_reports_the_refused_job_and_the_others_continue(project):
    make_character(project)
    r = run_frames(project, [frame_job("a", "Pip waves."), frame_job("b", "An empty hill.")], dry_run=True)
    assert [x.status for x in r] == ["fail", "planned"]


def test_character_check_reaches_refs_but_the_command_only_checks_frames(project):
    make_character(project)
    path = write_jobs(project, [img_job("a", prompt="Pip waves job-a")])
    assert [x.status for x in run_jobs(project, path, backend=FakeImages())] == ["saved"]  # refs: not checked


def test_a_job_that_makes_the_characters_own_reference_is_not_checked(project):
    make_character(project)
    job = {"id": "p", "out": "02_references/characters/pip_robot/portrait.png", "prompt": "Portrait of Pip."}
    assert [x.status for x in run_frames(project, [job])] == ["saved"]


def test_frames_command_refuses_through_the_cli(project, monkeypatch):
    make_character(project)
    write_jobs(project, [frame_job("a", "Pip waves.")], rel="03_frames/frames.json")
    monkeypatch.chdir(project)
    monkeypatch.setattr("story_shorts.jobs.image_backend_for", lambda model, root: FakeImages())
    assert main(["frames"]) == 1
