from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppPaths:
    root: Path
    library: Path
    covers: Path
    backups: Path
    backgrounds: Path
    database: Path

    @classmethod
    def create(cls) -> "AppPaths":
        local_app_data = os.environ.get("LOCALAPPDATA")
        root = Path(local_app_data) / "QingduReader" if local_app_data else Path.home() / ".qingdu_reader"
        paths = cls(
            root=root,
            library=root / "library",
            covers=root / "covers",
            backups=root / "backups",
            backgrounds=root / "backgrounds",
            database=root / "reader.db",
        )
        for directory in (paths.root, paths.library, paths.covers, paths.backups, paths.backgrounds):
            directory.mkdir(parents=True, exist_ok=True)
        return paths

    def relative_to_root(self, path: str | Path | None) -> str | None:
        if not path:
            return None
        try:
            return str(Path(path).resolve().relative_to(self.root.resolve()))
        except ValueError:
            return str(path)

    def resolve_resource(self, rel_or_abs: str | None) -> Path | None:
        if not rel_or_abs:
            return None
        path = Path(rel_or_abs)
        return path if path.is_absolute() else self.root / path
