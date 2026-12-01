"""Embed the digest of the exact release extension in the corresponding app build."""
import hashlib
import os
from pathlib import Path

archives = list(Path(".").glob("localpdf-pyext-*.zip"))
if len(archives) != 1:
    raise SystemExit("Expected exactly one platform extension ZIP")
with archives[0].open("rb") as source:
    digest = hashlib.file_digest(source, "sha256").hexdigest()
with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as env:
    env.write(f"LOCALPDF_PYEXT_SHA256={digest}\n")
print(f"Pinned {archives[0].name}: {digest}")
