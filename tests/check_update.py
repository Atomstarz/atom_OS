"""Read back this workflow's own uploaded package without installing it again."""
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, "/usr/lib/atom-desktop/desktop")
import start

run_id = int(os.environ["GITHUB_RUN_ID"])
number = int(os.environ["GITHUB_RUN_NUMBER"])
# Artifact metadata can take a few seconds to appear after upload.
for wait in (2, 5, 0):
    try:
        raw = start.download(run_id)
        break
    except ValueError:
        if not wait:
            raise
        time.sleep(wait)
with tempfile.TemporaryDirectory() as work:
    package, version = start.unpack(raw, Path(work), number)
    if start.installed_version() != version or package.read_bytes() != (Path("dist") / package.name).read_bytes():
        raise RuntimeError("Downloaded bytes or installed package version do not match")
    print(f"Downloaded and verified {version}")
print("Last successful main build:", start.latest())
