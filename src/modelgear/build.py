"""Tells whether a running modelgear has the same code as the one on disk."""

import hashlib
from pathlib import Path


def fingerprint() -> str:
    """Changes whenever modelgear's own code does, even if its version number stays the same."""
    here = Path(__file__).parent
    digest = hashlib.sha256()
    for path in sorted(here.rglob("*.py")):
        digest.update(path.relative_to(here).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:16]
