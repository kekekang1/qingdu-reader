from __future__ import annotations

import base64
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .database import DatabaseService
from .paths import AppPaths


BACKUP_VERSION = 1


class BackupService:
    def __init__(self, paths: AppPaths, database: DatabaseService):
        self.paths = paths
        self.database = database

    def export_backup(self, target: str | Path | None = None) -> Path:
        if target:
            path = Path(target)
        else:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            path = self.paths.backups / f"qingdu-backup-{stamp}.json"
        path.parent.mkdir(parents=True, exist_ok=True)

        dump = self.database.dump_tables()
        resources = []
        seen: set[str] = set()
        for book in dump.get("books", []):
            for key in ("library_path", "cover_path"):
                value = book.get(key)
                if not value:
                    continue
                file_path = Path(value)
                if file_path.exists() and str(file_path) not in seen:
                    seen.add(str(file_path))
                    rel = self.paths.relative_to_root(file_path)
                    resources.append(
                        {
                            "relative_path": rel,
                            "data_base64": base64.b64encode(file_path.read_bytes()).decode("ascii"),
                        }
                    )
        for setting in dump.get("settings", []):
            if setting.get("key") != "custom_background_image":
                continue
            file_path = self.paths.resolve_resource(setting.get("value"))
            if file_path and file_path.exists() and str(file_path) not in seen:
                seen.add(str(file_path))
                rel = self.paths.relative_to_root(file_path)
                resources.append(
                    {
                        "relative_path": rel,
                        "data_base64": base64.b64encode(file_path.read_bytes()).decode("ascii"),
                    }
                )
        payload: dict[str, Any] = {
            "version": BACKUP_VERSION,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "tables": dump,
            "resources": resources,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.database.add_backup_record(str(path))
        return path

    def restore_backup(self, source: str | Path) -> None:
        path = Path(source)
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != BACKUP_VERSION:
            raise ValueError("备份版本不兼容。")

        for resource in payload.get("resources", []):
            rel = resource.get("relative_path")
            data = resource.get("data_base64")
            if not rel or not data:
                continue
            target = self.paths.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(base64.b64decode(data.encode("ascii")))

        self.database.replace_from_dump(payload.get("tables", {}))
