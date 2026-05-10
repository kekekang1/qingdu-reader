from __future__ import annotations

import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from qingdu_reader.core.database import DatabaseService
from bs4 import BeautifulSoup

from qingdu_reader.core.importers import (
    BookImporter,
    ordered_epub_document_items,
    rewrite_epub_image_sources,
    save_cover_image_bytes,
    split_txt_chapters,
    strip_images_from_html,
)
from qingdu_reader.core.paths import AppPaths


class CoreTests(unittest.TestCase):
    def test_split_txt_chapters_detects_chinese_titles(self) -> None:
        text = "序\n\n第一章 开始\n内容一\n\n第二章 继续\n内容二"
        chapters = split_txt_chapters(text)
        self.assertGreaterEqual(len(chapters), 2)
        self.assertIn("第一章", chapters[-2]["title"])

    def test_database_reading_seconds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = DatabaseService(Path(tmp) / "reader.db")
            book_id = db.add_book(
                {
                    "title": "测试书",
                    "author": "作者",
                    "format": "TXT",
                    "source_path": "source.txt",
                    "library_path": "library.txt",
                    "cover_path": "",
                    "status": "ready",
                },
                [{"idx": 0, "title": "正文", "content": "内容", "locator": "0"}],
            )
            daily, shown = db.increment_reading(book_id, 3)
            self.assertEqual(daily, 3)
            self.assertFalse(shown)
            self.assertEqual(db.total_reading_seconds(), 3)
            db.reset_book_seconds(book_id)
            self.assertEqual(db.total_reading_seconds(), 0)
            db.close()

    def test_default_settings_include_wheel_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = DatabaseService(Path(tmp) / "reader.db")
            self.assertEqual(db.get_settings()["wheel_mode"], "scroll")
            db.close()

    def test_epub_image_sources_can_be_rewritten_or_stripped(self) -> None:
        soup = BeautifulSoup('<body><p>文字</p><img src="../Images/pic.png" /></body>', "html.parser")
        rewrite_epub_image_sources(soup, "Text/chapter1.xhtml", {"Images/pic.png": "file:///tmp/pic.png"})
        self.assertEqual(soup.find("img")["src"], "file:///tmp/pic.png")
        self.assertEqual(strip_images_from_html(str(soup)), "文字")

    def test_cover_bytes_are_saved_as_displayable_png(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            buffer = BytesIO()
            Image.new("RGB", (80, 120), "#2f5f4a").save(buffer, "JPEG")
            target = Path(tmp) / "cover.png"
            self.assertTrue(save_cover_image_bytes(buffer.getvalue(), target))
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_epub_documents_follow_spine_order(self) -> None:
        class Item:
            def __init__(self, item_id: str, name: str):
                self.item_id = item_id
                self.name = name

            def get_type(self) -> int:
                return 9

            def get_name(self) -> str:
                return self.name

        class Book:
            spine = [("c1", "yes"), ("c2", "yes"), ("c3", "yes")]

            def __init__(self):
                self.items = [
                    Item("c3", "Text/Chapter_0003.xhtml"),
                    Item("c1", "Text/Chapter_0001.xhtml"),
                    Item("c2", "Text/Chapter_0002.xhtml"),
                ]

            def get_item_with_id(self, item_id: str):
                return next((item for item in self.items if item.item_id == item_id), None)

            def get_items_of_type(self, _item_type: int):
                return list(self.items)

        names = [item.get_name() for item in ordered_epub_document_items(Book(), 9)]
        self.assertEqual(
            names,
            ["Text/Chapter_0001.xhtml", "Text/Chapter_0002.xhtml", "Text/Chapter_0003.xhtml"],
        )

    def test_import_txt_copies_file_and_creates_cover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sample.txt"
            source.write_text("第一章 开始\n内容\n\n第二章 继续\n内容", encoding="utf-8")
            paths = AppPaths(
                root=root / "data",
                library=root / "data" / "library",
                covers=root / "data" / "covers",
                backups=root / "data" / "backups",
                backgrounds=root / "data" / "backgrounds",
                database=root / "data" / "reader.db",
            )
            for directory in (paths.root, paths.library, paths.covers, paths.backups, paths.backgrounds):
                directory.mkdir(parents=True, exist_ok=True)
            db = DatabaseService(paths.database)
            importer = BookImporter(paths, db)
            book_id = importer.import_file(source)
            book = db.get_book(book_id)
            self.assertEqual(book["format"], "TXT")
            self.assertTrue(Path(book["library_path"]).exists())
            self.assertTrue(Path(book["cover_path"]).exists())
            self.assertGreaterEqual(len(db.get_chapters(book_id)), 2)
            db.close()


if __name__ == "__main__":
    unittest.main()
