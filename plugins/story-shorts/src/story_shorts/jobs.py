"""Job engine behind `refs` and `frames`: a jobs file is a list of image jobs run in order.

Job types: image generation (prompt, optional refs), and the local jobs compose, lineup,
floorplan and crop, which never call a model and are rebuilt on every run. Every path in a
jobs file is relative to the project root.
"""
import io
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from story_shorts import spend
from story_shorts.characters import named_characters
from story_shorts.backends import ImageBackend, image_backend_for
from story_shorts.project import ProjectError, load_config
from story_shorts.variables import expand, read_md_section, resolve_variables

LOCAL_KEYS = ("compose", "lineup", "floorplan", "crop")
ATTEMPTS = 3


@dataclass
class JobResult:
    id: str
    out: str
    status: str  # built | saved | skip | fail | planned | wait
    note: str = ""
    usd: float = 0.0


def load_spec(root: Path, path: Path) -> dict:
    """Read a jobs file. "variables_from" merges that file's variables and style_suffix
    underneath this file's own; variables and style_suffix come back resolved."""
    root = Path(root)
    path = Path(path)
    path = path if path.is_absolute() else root / path
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ProjectError(f"jobs file not found: {path}") from None
    except json.JSONDecodeError as e:
        raise ProjectError(f"{path.name} is not valid JSON: {e}") from None
    check_jobs(spec, path.name)
    return resolve_spec(root, spec)


def check_jobs(spec, name: str) -> None:
    """A jobs file is an object whose "jobs" (if given) is a list of objects, each with a string "id" and "out"."""
    if not isinstance(spec, dict):
        raise ProjectError(f'{name}: expected a JSON object with a "jobs" list')
    jobs = spec.get("jobs", [])
    if not isinstance(jobs, list):
        raise ProjectError(f'{name}: "jobs" must be a list of job objects')
    for n, job in enumerate(jobs, 1):
        if not isinstance(job, dict):
            raise ProjectError(f'{name}: job {n} must be an object with an "id" and an "out"')
        for key in ("id", "out"):
            if not isinstance(job.get(key), str) or not job[key].strip():
                which = job["id"] if key == "out" else n
                raise ProjectError(f'{name}: job {which} needs a string "{key}"')


def resolve_spec(root: Path, spec: dict, read_style: bool = True) -> dict:
    """The part of load_spec after reading the file: merge "variables_from" and resolve.
    read_style=False leaves style_suffix unread (prompts never uses it)."""
    root = Path(root)
    variables, style = {}, ""
    base_ref = spec.get("variables_from")
    if base_ref:
        try:
            base = json.loads((root / base_ref).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ProjectError(f"variables_from file not found: {base_ref}") from None
        except json.JSONDecodeError as e:
            raise ProjectError(f"variables_from file {base_ref} is not valid JSON: {e}") from None
        if not isinstance(base, dict):
            raise ProjectError(f"variables_from file {base_ref}: expected a JSON object")
        variables.update(base.get("variables", {}))
        style = base.get("style_suffix", "")
    variables.update(spec.get("variables", {}))
    style = spec.get("style_suffix", style)
    if style.startswith("@"):
        style = read_md_section(root, style) if read_style else ""
    spec["variables"] = resolve_variables(root, variables)
    spec["style_suffix"] = style
    return spec


def _sources(job: dict) -> list[str]:
    if "lineup" in job:
        return [i["image"] for i in job["lineup"]["items"]]
    if "floorplan" in job:
        return [job["floorplan"]]
    if "crop" in job:
        return [job["crop"]["image"]]
    return job.get("compose", job.get("refs", []))


def missing_character_refs(root: Path, job: dict, prompt: str) -> list:
    """The characters (folder names) that `prompt` names and that have reference images, none of which is in the
    job's refs. A job that makes a character's own reference (its output is in that folder) is not checked."""
    refs = {r.replace("\\", "/") for r in job.get("refs", [])}
    out = str(job["out"]).replace("\\", "/")
    missing = []
    for d in named_characters(root, prompt):
        rel = d.relative_to(root).as_posix() + "/"
        if not out.startswith(rel) and not any(r.startswith(rel) for r in refs):
            missing.append(d.name)
    return missing


def _build_local(root: Path, job: dict):
    from PIL import Image

    from story_shorts import lineup as lu

    if "floorplan" in job:
        from story_shorts import floor_plan

        def resolve(ref):
            try:
                return read_md_section(root, ref)
            except ProjectError as e:
                raise OSError(str(e)) from None

        svg, sheet, drift = floor_plan.build(root / job["floorplan"], resolve=resolve)
        (root / job["out"]).parent.mkdir(parents=True, exist_ok=True)
        (root / job["out"]).with_suffix(".svg").write_text(svg, encoding="utf-8")
        for k in drift:
            msg = k if k.startswith("could not") else f"'{k}' is on the plan but missing from the written layout"
            print(f"warn   {job['id']}: {msg}")
        return sheet
    if "lineup" in job:
        return lu.lineup(root, job, Image)
    if "crop" in job:  # {"image": path, "box": [left, top, right, bottom] in pixels}
        return Image.open(root / job["crop"]["image"]).convert("RGB").crop(tuple(job["crop"]["box"]))
    return lu.compose(root, job, Image)


def run_job_list(root, spec: dict, jobs: list[dict], *, force=False, model=None, dry_run=False,
                 backend: ImageBackend | None = None, command="refs", on_saved=None,
                 character_refs=False) -> list[JobResult]:
    """Run jobs in order. spec is a loaded spec (see load_spec). The backend is created lazily,
    at the first job that needs generation, so local-only runs work without an API key.
    on_saved(job), if given, runs right after each generated image is saved and its spend recorded.
    character_refs=True refuses (fails, with no call) an image job whose prompt names a character that has a
    references folder when none of that character's images is in the job's refs; `"no_character_refs": true`
    on a job opts out (for example a silhouette, or a character too small to read)."""
    from PIL import Image

    from story_shorts.lineup import save_atomic

    root = Path(root)
    cfg = load_config(root)
    default_model = model or spec.get("model") or cfg.models["image"]
    size = spec.get("image_size", cfg.image_size)
    variables = spec.get("variables", {})
    style = spec.get("style_suffix", "")
    backends: dict[bool, ImageBackend] = {}
    planned_outs: set[Path] = set()
    results: list[JobResult] = []
    estimate: list[tuple[str, float]] = []

    def finish(job, status, note="", usd=0.0, line=None):
        results.append(JobResult(job["id"], job["out"], status, note, usd))
        if line:
            print(line)

    if not dry_run and backend is None:  # preflight: a missing key stops the run before any work or spend
        for job in jobs:
            if any(k in job for k in LOCAL_KEYS) or "prompt" not in job:
                continue
            if (root / job["out"]).exists() and not force:
                continue
            kind = "/" in job.get("model", default_model)
            if kind not in backends:
                backends[kind] = image_backend_for(job.get("model", default_model), root)

    for job in jobs:
        out = root / job["out"]
        local = any(k in job for k in LOCAL_KEYS)
        inputs = [root / p for p in _sources(job)]
        missing = [p for p in _sources(job) if not (root / p).exists() and not (dry_run and root / p in planned_outs)]
        if missing:
            note = f"missing {', '.join(missing)}"
            finish(job, "fail", note, line=f"FAIL   {job['id']}: {note}")
            continue
        job_model = job.get("model", default_model)

        if not local and out.exists() and not force:
            finish(job, "skip", "exists", line=f"skip   {job['out']} (exists)")
            continue
        if not local and "prompt" not in job:
            finish(job, "fail", "no prompt", line=f"FAIL   {job['id']}: no prompt")
            continue
        prompt = expand(job["prompt"], variables) if not local else ""
        if character_refs and not local and not job.get("no_character_refs"):
            lacking = missing_character_refs(root, job, prompt)
            if lacking:
                note = (f"the prompt names {', '.join(lacking)} but no reference of theirs is attached; add the "
                        'character sheet and the closest pose to "refs" (without it the model follows the words '
                        'alone and exaggerates them), or set "no_character_refs": true on the job')
                finish(job, "fail", note, line=f"FAIL   {job['id']}: {note}")
                continue
        if dry_run:
            planned_outs.add(out)
            finish(job, "planned", line=f"plan   {job['out']} ({'local' if local else job_model})")
            if not local:
                estimate.append((job["id"], cfg.prices["image"]))
            continue

        if local:
            try:
                err = save_atomic(_build_local(root, job), out)
            except Exception as e:
                err = f"{type(e).__name__}: {str(e)[:300]}"
            if err:
                finish(job, "fail", err, line=f"FAIL   {job['id']}: {err}")
            else:
                finish(job, "built", line=f"built  {job['out']}")
            continue

        # The style paragraph is only added for ``refs`` jobs by default.
        # For ``frames`` jobs (or any other command) the default is to *not* add it,
        # unless the job explicitly sets ``use_style: true``.
        if style and job.get("use_style", False) and command == "refs":
            prompt += " " + style
        if backend is not None:
            active = backend
        else:
            active = backends["/" in job_model]  # built by the preflight
        data, usd, note = None, 0.0, ""
        aspect = job.get("aspect", cfg.aspect)  # a job without one has the film's shape
        for attempt in range(1, ATTEMPTS + 1):
            try:
                data, usd = active.generate(job_model, inputs, prompt, aspect, job.get("size", size))
                break
            except Exception as e:  # network / quota / safety errors
                note = f"{type(e).__name__}: {str(e)[:300]}"
            print(f"retry  {job['id']} attempt {attempt}: {note}")
            if attempt < ATTEMPTS:  # no wait after the last attempt
                time.sleep(5 * attempt)
        if data is None:
            finish(job, "fail", note, line=f"FAIL   {job['id']}: {note}")
            continue

        # Detect unchanged output: compare the generated bytes with the first input file (if any).
        unchanged = False
        if inputs:
            try:
                first_input = (root / inputs[0]).read_bytes()
                if data == first_input:
                    unchanged = True
            except Exception:
                pass

        if unchanged:
            # Treat as a failure (no spend, no saved file) to avoid billing for no change.
            finish(job, "fail", "unchanged output", line=f"FAIL   {job['id']}: unchanged output")
            continue

        try:
            img = Image.open(io.BytesIO(data))
            dims = f"{img.width}x{img.height}"
            err = save_atomic(img, out)
        except Exception as e:
            dims, err = "", f"{type(e).__name__}: {str(e)[:300]}"
        if err:  # the call was made and billed: the spend log says so even though no image was saved
            spend.record(root, command, job["id"], usd, detail=f"{job_model}; billed, image not saved: {err[:200]}")
            finish(job, "fail", err, usd=usd, line=f"FAIL   {job['id']}: {err}")
            continue
        spend.record(root, command, job["id"], usd, detail=job_model)
        price = f", US${usd:.3f}" if usd else ""
        finish(job, "saved", usd=usd, line=f"saved  {job['out']} ({job_model}, {dims}{price})")
        if on_saved is not None:
            on_saved(job)

    if dry_run:
        print(spend.format_estimate(estimate))
    return results


def run_jobs(root, jobs_path: Path, *, only=None, force=False, model=None, dry_run=False,
             backend: ImageBackend | None = None, command="refs", character_refs=False) -> list[JobResult]:
    """
    Load a jobs file and run the selected jobs.

    * ``only`` can be a comma‑separated list of exact job ids. If provided and no job matches,
      a ``ProjectError`` is raised.
    * ``command`` determines whether style text is appended (only for the ``refs`` command).
    """
    spec = load_spec(root, jobs_path)

    # Parse the ``--only`` argument: a comma‑separated list of exact ids.
    if only:
        wanted = [s.strip() for s in only.split(",") if s.strip()]
        if not wanted:
            raise ProjectError("no job ids specified for --only")
        jobs = [j for j in spec.get("jobs", []) if j.get("id") in wanted]
        if not jobs:
            raise ProjectError(f'no jobs match the ids: {", ".join(wanted)}')
    else:
        jobs = spec.get("jobs", [])

    return run_job_list(root, spec, jobs, force=force, model=model, dry_run=dry_run,
                        backend=backend, command=command, character_refs=character_refs)


def add_job_flags(parser) -> None:
    parser.add_argument("--only", help="only run jobs whose id contains this text")
    parser.add_argument("--force", action="store_true", help="overwrite existing images")
    parser.add_argument("--model", help="override the jobs file's model (a 'vendor/name' id runs on OpenRouter)")
    parser.add_argument("--dry-run", action="store_true", help="print the planned jobs and an estimate; spend nothing")


def run_command(args, jobs_file: str, command: str) -> int:
    """Shared body of `refs` and `frames`: exit 1 if any job failed."""
    from story_shorts.project import find_root

    root = find_root()
    results = run_jobs(root, Path(jobs_file), only=args.only, force=args.force, model=args.model,
                       dry_run=args.dry_run, command=command, character_refs=command == "frames")
    failed = [r for r in results if r.status == "fail"]
    if failed:
        print(f"{len(failed)} job(s) failed: {', '.join(r.id for r in failed)}", file=sys.stderr)
        return 1
    return 0
