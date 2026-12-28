import shutil
from pathlib import Path

def cleanup_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)

def ensure_parent(file_path: Path) -> Path:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    return file_path
