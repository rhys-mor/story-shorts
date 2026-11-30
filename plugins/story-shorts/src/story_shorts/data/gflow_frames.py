"""Upload images to a Flow project once and print their Flow media ids.

Usage (flow_shot.py starts this inside the gflow container):
  python3 /scripts/gflow_frames.py PROJECT_ID "PROJECT TITLE" /output/a.png [/output/b.png ...]

gflow uploads a fresh, uniquely named copy of every start and end frame on every
video call, so each take adds two more images to the project's library. Its own
"upload once" path for image references (gflow #772) records an upload in its
catalog; this script uses that path for frames. An image already recorded for
this project (same file, same bytes) is reused without any upload. The video tool
then takes the media id as initial_frame / end_frame and selects the existing
library image instead of uploading again.

Prints one line: FRAMES_JSON {"/output/a.png": {"media_id": "...", "reused": true}, ...}
A null media_id means that file could not be uploaded in place; pass its path instead.
"""
import asyncio
import json
import sys
from pathlib import Path

from gflow_cli.api.client import FlowApiClient
from gflow_cli.api.dto import ProjectInfo
from gflow_cli.config import get_settings
from gflow_cli.data.recorder import OperationRecorder
from gflow_cli.services.reference_uploads import _recorded_upload, _upload


async def main(project_id, title, paths):
    settings = get_settings()
    home = Path("/data/gflow")
    profile_dir = home / f"profile_{settings.profile}"
    if not profile_dir.is_dir():  # the image's default profile name differs: use the only signed-in one
        profile_dir = next(home.glob("profile_*"))
    profile_name = profile_dir.name.removeprefix("profile_")
    recorder = OperationRecorder.open(settings)
    project = ProjectInfo(project_id=project_id, title=title)

    found, todo = {}, []
    for path in map(Path, paths):
        ref = _recorded_upload(recorder, profile_name, path, project_id)
        if ref is not None:
            found[str(path)] = {"media_id": ref.name, "reused": True}
        else:
            todo.append(path)
    if todo:
        async with FlowApiClient(profile_dir=profile_dir) as client:
            for path in todo:
                ref = await _upload(client, recorder, profile_name, profile_dir, project, path)
                found[str(path)] = {"media_id": ref.name if ref else None, "reused": False}
    print("FRAMES_JSON " + json.dumps(found), flush=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
