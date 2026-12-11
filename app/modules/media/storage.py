"""Immutable file writes for local disks or a configured Cloud Storage FUSE mount.

Publication visibility is controlled by Mongo after every file closes successfully;
the temporary rename is not treated as a GCS transaction or distributed lock.
"""

import hashlib
import secrets
from pathlib import Path

from app.core.errors import NuvlyError


def write_immutable(destination: Path, content: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if hashlib.sha256(destination.read_bytes()).digest() != hashlib.sha256(content).digest():
            raise NuvlyError("Se conserva un archivo anterior que necesita revisión.", 409, "MEDIA_STORAGE_CONFLICT")
        return
    temporary = destination.with_suffix(destination.suffix + "." + secrets.token_hex(8) + ".tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
