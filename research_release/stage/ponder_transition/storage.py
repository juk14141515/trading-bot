import json
import os
from pathlib import Path
import tempfile


def read_json(path, limit=8_000_000):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > limit:
        raise ValueError("Unsafe or oversized input")
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".transition-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def dataset_path(root, relative):
    root = Path(root).resolve()
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("Relative dataset path required")
    path = root / relative
    if any(part == ".." for part in Path(relative).parts):
        raise ValueError("Dataset path escapes research directory")
    current = path
    while current != root:
        if current.is_symlink():
            raise ValueError("Dataset symlinks are not accepted")
        current = current.parent
        if current == current.parent and current != root:
            raise ValueError("Dataset path escapes research directory")
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or resolved.suffix != ".json":
        raise ValueError("Normalized JSON dataset required")
    return resolved
