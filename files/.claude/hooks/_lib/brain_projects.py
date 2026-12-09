"""Which project folder a path belongs to, and where its lessons live.

Per-project lessons (a published per-epic memory, made automatic; {{OWNER}}, 2026-11-25): the night
job writes `projects/<id>/lessons.md` from the sessions that worked in a project, and the
`project-lessons` hook shows it the first time a session touches that project.

A project is a folder under `projects/`. A first-level folder is a project unless it is a group:
no README.md and at least one subfolder; then each of its subfolders is a project. Loose files in
a group belong to no project, nor does `projects/project-template/`.
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Optional

LESSONS = "lessons.md"
SHOW_MAX = 4000  # characters of lessons shown to a session
EXCLUDED = {"project-template"}


def _rel(root: Path, path) -> Optional[PurePosixPath]:
    if not isinstance(path, str) or not path:
        return None
    p = Path(path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(root.resolve())
        except (ValueError, OSError):
            return None
    parts = PurePosixPath(p.as_posix()).parts
    if ".." in parts or not parts or parts[0] != "projects":
        return None
    return PurePosixPath(*parts)


def _is_group(folder: Path) -> bool:
    return (not (folder / "README.md").is_file()
            and any(c.is_dir() for c in folder.iterdir()))


def project_of(root: Path, path) -> Optional[str]:
    """The project id (`<name>` or `<group>/<name>`) of a path, or None."""
    rel = _rel(root, path)
    if rel is None or len(rel.parts) < 3:  # projects/<name>/<file> at least
        return None
    first = rel.parts[1]
    folder = root / "projects" / first
    # a symlinked folder could point outside the brain: never a project (lessons are written there)
    if first in EXCLUDED or folder.is_symlink() or not folder.is_dir():
        return None
    if _is_group(folder):
        sub = folder / rel.parts[2]
        if len(rel.parts) < 4 or sub.is_symlink() or not sub.is_dir():
            return None
        return f"{first}/{rel.parts[2]}"
    return first


def lessons_path(root: Path, pid: str) -> Path:
    return root / "projects" / pid / LESSONS
