from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable


DEFAULT_SETTINGS: dict[str, str] = {
    "font_family": "Microsoft YaHei UI",
    "font_size": "20",
    "theme": "system",
    "background_mode": "paper",
    "custom_background_color": "#f4e8c4",
    "custom_background_image": "",
    "page_turn_mode": "click",
    "wheel_mode": "scroll",
    "pdf_mode": "page",
    "daily_limit_seconds": "7200",
    "custom_timer_due_at": "",
    "custom_timer_minutes": "30",
    "immersive_toolbar": "hover",
    "load_epub_images": "1",
}


class DatabaseService:
    def __init__(self, database_path: Path):
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.database_path)
        self.conn.row_factory = sqlite3.Row
        self.initialize()

    @contextmanager
    def transaction(self):
        try:
            yield
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def initialize(self) -> None:
        self.conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;

            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                author TEXT,
                format TEXT NOT NULL,
                source_path TEXT,
                library_path TEXT NOT NULL,
                cover_path TEXT,
                added_at TEXT NOT NULL,
                total_seconds INTEGER NOT NULL DEFAULT 0,
                current_locator TEXT,
                progress_percent REAL NOT NULL DEFAULT 0,
                last_opened_at TEXT,
                status TEXT NOT NULL DEFAULT 'ready'
            );

            CREATE TABLE IF NOT EXISTS chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                idx INTEGER NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                locator TEXT,
                UNIQUE(book_id, idx)
            );

            CREATE TABLE IF NOT EXISTS bookmarks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                locator TEXT NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS daily_reading (
                day TEXT PRIMARY KEY,
                seconds INTEGER NOT NULL DEFAULT 0,
                notice_shown INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS backup_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        with self.transaction():
            for key, value in DEFAULT_SETTINGS.items():
                self.conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)",
                    (key, value),
                )

    def close(self) -> None:
        self.conn.close()

    def add_book(self, book: dict[str, Any], chapters: Iterable[dict[str, Any]]) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self.transaction():
            cursor = self.conn.execute(
                """
                INSERT INTO books(
                    title, author, format, source_path, library_path, cover_path,
                    added_at, status, current_locator, progress_percent
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    book["title"],
                    book.get("author") or "未知作者",
                    book["format"],
                    book.get("source_path"),
                    book["library_path"],
                    book.get("cover_path"),
                    now,
                    book.get("status", "ready"),
                    book.get("current_locator"),
                    float(book.get("progress_percent", 0)),
                ),
            )
            book_id = int(cursor.lastrowid)
            for chapter in chapters:
                self.conn.execute(
                    """
                    INSERT INTO chapters(book_id, idx, title, content, locator)
                    VALUES(?, ?, ?, ?, ?)
                    """,
                    (
                        book_id,
                        int(chapter["idx"]),
                        chapter["title"],
                        chapter.get("content", ""),
                        chapter.get("locator"),
                    ),
                )
            return book_id

    def list_books(self, query: str = "", sort: str = "added_desc") -> list[sqlite3.Row]:
        order_by = {
            "added_desc": "datetime(added_at) DESC",
            "added_asc": "datetime(added_at) ASC",
            "title_asc": "lower(title) ASC",
            "title_desc": "lower(title) DESC",
            "time_desc": "total_seconds DESC",
            "time_asc": "total_seconds ASC",
        }.get(sort, "datetime(added_at) DESC")
        params: list[Any] = []
        where = ""
        if query.strip():
            where = "WHERE title LIKE ? OR author LIKE ?"
            like = f"%{query.strip()}%"
            params.extend([like, like])
        return list(self.conn.execute(f"SELECT * FROM books {where} ORDER BY {order_by}", params))

    def get_book(self, book_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()

    def update_book_cover(self, book_id: int, cover_path: str) -> None:
        self.conn.execute("UPDATE books SET cover_path = ? WHERE id = ?", (cover_path, book_id))
        self.conn.commit()

    def delete_book(self, book_id: int) -> None:
        self.conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
        self.conn.execute(
            "DELETE FROM settings WHERE key IN (?, ?, ?)",
            (
                f"epub_parse_fingerprint:{book_id}",
                f"cover_extraction_fingerprint:{book_id}",
                f"cover_source:{book_id}",
            ),
        )
        self.conn.commit()

    def get_chapters(self, book_id: int) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM chapters WHERE book_id = ? ORDER BY idx ASC",
                (book_id,),
            )
        )

    def replace_chapters(self, book_id: int, chapters: Iterable[dict[str, Any]]) -> None:
        with self.transaction():
            self.conn.execute("DELETE FROM chapters WHERE book_id = ?", (book_id,))
            for chapter in chapters:
                self.conn.execute(
                    """
                    INSERT INTO chapters(book_id, idx, title, content, locator)
                    VALUES(?, ?, ?, ?, ?)
                    """,
                    (
                        book_id,
                        int(chapter["idx"]),
                        chapter["title"],
                        chapter.get("content", ""),
                        chapter.get("locator"),
                    ),
                )

    def update_progress(self, book_id: int, locator: dict[str, Any], progress_percent: float) -> None:
        self.conn.execute(
            """
            UPDATE books
            SET current_locator = ?, progress_percent = ?, last_opened_at = ?
            WHERE id = ?
            """,
            (
                json.dumps(locator, ensure_ascii=False),
                max(0.0, min(100.0, progress_percent)),
                datetime.now().isoformat(timespec="seconds"),
                book_id,
            ),
        )
        self.conn.commit()

    def mark_opened(self, book_id: int) -> None:
        self.conn.execute(
            "UPDATE books SET last_opened_at = ? WHERE id = ?",
            (datetime.now().isoformat(timespec="seconds"), book_id),
        )
        self.conn.commit()

    def increment_reading(self, book_id: int, seconds: int) -> tuple[int, bool]:
        today = date.today().isoformat()
        with self.transaction():
            self.conn.execute(
                "UPDATE books SET total_seconds = total_seconds + ? WHERE id = ?",
                (seconds, book_id),
            )
            self.conn.execute(
                """
                INSERT INTO daily_reading(day, seconds, notice_shown)
                VALUES(?, ?, 0)
                ON CONFLICT(day) DO UPDATE SET seconds = seconds + excluded.seconds
                """,
                (today, seconds),
            )
            row = self.conn.execute(
                "SELECT seconds, notice_shown FROM daily_reading WHERE day = ?",
                (today,),
            ).fetchone()
        return int(row["seconds"]), bool(row["notice_shown"])

    def reset_book_seconds(self, book_id: int) -> None:
        self.conn.execute("UPDATE books SET total_seconds = 0 WHERE id = ?", (book_id,))
        self.conn.commit()

    def total_reading_seconds(self) -> int:
        row = self.conn.execute("SELECT COALESCE(SUM(total_seconds), 0) AS total FROM books").fetchone()
        return int(row["total"])

    def get_today_reading(self) -> tuple[int, bool]:
        today = date.today().isoformat()
        row = self.conn.execute(
            "SELECT seconds, notice_shown FROM daily_reading WHERE day = ?",
            (today,),
        ).fetchone()
        if not row:
            return 0, False
        return int(row["seconds"]), bool(row["notice_shown"])

    def mark_daily_notice_shown(self) -> None:
        today = date.today().isoformat()
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO daily_reading(day, seconds, notice_shown)
                VALUES(?, 0, 1)
                ON CONFLICT(day) DO UPDATE SET notice_shown = 1
                """,
                (today,),
            )

    def get_settings(self) -> dict[str, str]:
        result = dict(DEFAULT_SETTINGS)
        rows = self.conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            result[str(row["key"])] = str(row["value"])
        return result

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.conn.commit()

    def set_settings(self, values: dict[str, str]) -> None:
        with self.transaction():
            for key, value in values.items():
                self.conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )

    def add_bookmark(self, book_id: int, locator: dict[str, Any], note: str) -> None:
        self.conn.execute(
            """
            INSERT INTO bookmarks(book_id, locator, note, created_at)
            VALUES(?, ?, ?, ?)
            """,
            (
                book_id,
                json.dumps(locator, ensure_ascii=False),
                note,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        self.conn.commit()

    def get_bookmarks(self, book_id: int) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM bookmarks WHERE book_id = ? ORDER BY datetime(created_at) DESC",
                (book_id,),
            )
        )

    def delete_bookmark(self, bookmark_id: int) -> None:
        self.conn.execute("DELETE FROM bookmarks WHERE id = ?", (bookmark_id,))
        self.conn.commit()

    def dump_tables(self) -> dict[str, list[dict[str, Any]]]:
        tables = ["books", "chapters", "bookmarks", "daily_reading", "settings", "backup_records"]
        result: dict[str, list[dict[str, Any]]] = {}
        for table in tables:
            rows = self.conn.execute(f"SELECT * FROM {table}").fetchall()
            result[table] = [dict(row) for row in rows]
        return result

    def replace_from_dump(self, dump: dict[str, list[dict[str, Any]]]) -> None:
        tables = ["backup_records", "settings", "daily_reading", "bookmarks", "chapters", "books"]
        with self.transaction():
            self.conn.execute("PRAGMA foreign_keys=OFF")
            for table in tables:
                self.conn.execute(f"DELETE FROM {table}")
            for table in ["books", "chapters", "bookmarks", "daily_reading", "settings", "backup_records"]:
                for row in dump.get(table, []):
                    columns = list(row.keys())
                    placeholders = ", ".join(["?"] * len(columns))
                    quoted = ", ".join(columns)
                    self.conn.execute(
                        f"INSERT INTO {table}({quoted}) VALUES({placeholders})",
                        [row[column] for column in columns],
                    )
            self.conn.execute("PRAGMA foreign_keys=ON")
            for key, value in DEFAULT_SETTINGS.items():
                self.conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)",
                    (key, value),
                )

    def add_backup_record(self, path: str) -> None:
        self.conn.execute(
            "INSERT INTO backup_records(path, created_at) VALUES(?, ?)",
            (path, datetime.now().isoformat(timespec="seconds")),
        )
        self.conn.commit()
