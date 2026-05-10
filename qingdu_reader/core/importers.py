from __future__ import annotations

import hashlib
import html
import re
import shutil
import uuid
from io import BytesIO
from urllib.parse import unquote
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .database import DatabaseService
from .paths import AppPaths


SUPPORTED_IMPORTS = {".txt", ".epub", ".pdf", ".mobi", ".azw", ".azw3"}
UNSUPPORTED_READ_FORMATS = {"MOBI", "AZW", "AZW3"}
EPUB_PARSE_VERSION = "epub-spine-toc-v3"
COVER_EXTRACTION_VERSION = "cover-auto-v2"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg"}


@dataclass
class ParsedBook:
    book: dict[str, Any]
    chapters: list[dict[str, Any]]


class ImportErrorWithHint(RuntimeError):
    pass


class BookImporter:
    def __init__(self, paths: AppPaths, database: DatabaseService):
        self.paths = paths
        self.database = database

    def import_file(self, source: str | Path) -> int:
        source_path = Path(source)
        if not source_path.exists():
            raise ImportErrorWithHint(f"文件不存在：{source_path}")
        suffix = source_path.suffix.lower()
        if suffix not in SUPPORTED_IMPORTS:
            raise ImportErrorWithHint(f"暂不支持导入 {suffix or '未知'} 格式。")

        token = f"{uuid.uuid4().hex}_{_safe_stem(source_path.stem)}"
        library_path = self.paths.library / f"{token}{suffix}"
        shutil.copy2(source_path, library_path)

        cover_path = self.paths.covers / f"{token}.png"
        parsed = self._parse(library_path, source_path, cover_path)
        book_id = self.database.add_book(parsed.book, parsed.chapters)
        if suffix == ".epub":
            self.database.set_setting(epub_parse_setting_key(book_id), epub_parse_fingerprint(library_path))
        if suffix in {".epub", ".pdf"}:
            self.database.set_setting(cover_extraction_setting_key(book_id), cover_extraction_fingerprint(library_path))
            self.database.set_setting(cover_source_setting_key(book_id), "auto")
        return book_id

    def _parse(self, library_path: Path, source_path: Path, cover_path: Path) -> ParsedBook:
        suffix = library_path.suffix.lower()
        if suffix == ".txt":
            return self._parse_txt(library_path, source_path, cover_path)
        if suffix == ".epub":
            return self._parse_epub(library_path, source_path, cover_path)
        if suffix == ".pdf":
            return self._parse_pdf(library_path, source_path, cover_path)
        return self._parse_unsupported(library_path, source_path, cover_path)

    def refresh_cover(self, library_path: str | Path, cover_path: str | Path) -> bool:
        library_path = Path(library_path)
        cover_path = Path(cover_path)
        suffix = library_path.suffix.lower()
        if suffix == ".epub":
            try:
                from ebooklib import ITEM_COVER, ITEM_DOCUMENT
                from ebooklib import epub
            except Exception as exc:
                raise ImportErrorWithHint("读取 EPUB 需要安装 EbookLib。") from exc
            book = epub.read_epub(str(library_path))
            return self._extract_epub_cover(book, cover_path, ITEM_DOCUMENT, ITEM_COVER)
        if suffix == ".pdf":
            return self._extract_pdf_cover(library_path, cover_path)
        return False

    def _base_book(
        self,
        title: str,
        author: str | None,
        fmt: str,
        source_path: Path,
        library_path: Path,
        cover_path: Path,
        status: str = "ready",
    ) -> dict[str, Any]:
        if not cover_path.exists():
            create_placeholder_cover(title, author or "未知作者", cover_path)
        return {
            "title": title.strip() or library_path.stem,
            "author": (author or "未知作者").strip() or "未知作者",
            "format": fmt,
            "source_path": str(source_path),
            "library_path": str(library_path),
            "cover_path": str(cover_path),
            "status": status,
            "current_locator": '{"chapter": 0}',
            "progress_percent": 0,
        }

    def _parse_txt(self, library_path: Path, source_path: Path, cover_path: Path) -> ParsedBook:
        text = read_text_guess(library_path)
        title = library_path.stem
        chapters = split_txt_chapters(text)
        create_placeholder_cover(title, "未知作者", cover_path)
        return ParsedBook(
            self._base_book(title, "未知作者", "TXT", source_path, library_path, cover_path),
            chapters,
        )

    def _parse_epub(self, library_path: Path, source_path: Path, cover_path: Path) -> ParsedBook:
        try:
            from bs4 import BeautifulSoup
            from ebooklib import ITEM_COVER, ITEM_DOCUMENT
            from ebooklib import epub
        except Exception as exc:
            raise ImportErrorWithHint("读取 EPUB 需要安装 EbookLib 和 BeautifulSoup4。") from exc

        book = epub.read_epub(str(library_path))
        title_meta = book.get_metadata("DC", "title")
        author_meta = book.get_metadata("DC", "creator")
        title = title_meta[0][0] if title_meta else library_path.stem
        author = author_meta[0][0] if author_meta else "未知作者"

        self._extract_epub_cover(book, cover_path, ITEM_DOCUMENT, ITEM_COVER)

        chapters: list[dict[str, Any]] = []
        assets_dir = self.paths.root / "epub_assets" / library_path.stem
        asset_map = self._extract_epub_assets(book, assets_dir)
        toc_titles = epub_toc_title_map(book)
        for item in ordered_epub_document_items(book, ITEM_DOCUMENT):
            soup = BeautifulSoup(item.get_content(), "html.parser")
            for tag in soup(["script", "style"]):
                tag.decompose()
            heading = soup.find(["h1", "h2", "h3", "title"])
            item_name = item.get_name()
            text = normalize_text(html.unescape(soup.get_text("\n", strip=True)))
            first_line = text.splitlines()[0].strip() if text else ""
            heading_text = heading.get_text(" ", strip=True) if heading else ""
            chapter_title = toc_titles.get(normalize_epub_ref(item_name)) or heading_text or first_line or f"章节 {len(chapters) + 1}"
            rewrite_epub_image_sources(soup, item.get_name(), asset_map)
            body = soup.body or soup
            content_html = str(body)
            chapters.append(
                {
                    "idx": len(chapters),
                    "title": chapter_title[:120],
                    "content": content_html,
                    "locator": f"html:{item_name}",
                }
            )
        if not chapters:
            chapters = [{"idx": 0, "title": "正文", "content": "此 EPUB 未能解析出正文。", "locator": "0"}]
        return ParsedBook(
            self._base_book(title, author, "EPUB", source_path, library_path, cover_path),
            chapters,
        )

    def epub_parse_fingerprint(self, library_path: Path) -> str:
        return epub_parse_fingerprint(library_path)

    def _extract_epub_assets(self, book: Any, assets_dir: Path) -> dict[str, str]:
        assets_dir.mkdir(parents=True, exist_ok=True)
        mapping: dict[str, str] = {}
        for item in book.get_items():
            media_type = getattr(item, "media_type", "") or ""
            name = item.get_name()
            if not (media_type.startswith("image/") or Path(name).suffix.lower() in IMAGE_EXTENSIONS):
                continue
            target = assets_dir / _safe_asset_path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(item.get_content())
            uri = target.resolve().as_uri()
            keys = {normalize_epub_ref(name), Path(name).name, unquote(normalize_epub_ref(name))}
            for key in keys:
                mapping[key] = uri
        return mapping

    def _extract_epub_cover(
        self,
        book: Any,
        cover_path: Path,
        item_document_type: int,
        item_cover_type: int | None = None,
    ) -> bool:
        try:
            from bs4 import BeautifulSoup
        except Exception as exc:
            raise ImportErrorWithHint("读取 EPUB 封面需要安装 BeautifulSoup4。") from exc

        items = list(book.get_items())
        by_name: dict[str, Any] = {}
        for item in items:
            name = normalize_epub_ref(item.get_name())
            by_name[name] = item
            by_name[Path(name).name] = item

        def save_item(item: Any | None) -> bool:
            if item is None or not is_epub_image_item(item):
                return False
            return save_cover_image_bytes(item.get_content(), cover_path)

        if item_cover_type is not None:
            for item in items:
                try:
                    if item.get_type() == item_cover_type and save_item(item):
                        return True
                except Exception:
                    continue

        for item in items:
            props = epub_item_properties(item)
            if "cover-image" in props and save_item(item):
                return True

        for ref in epub_cover_metadata_refs(book):
            if save_item(book.get_item_with_id(ref)):
                return True
            key = normalize_epub_ref(ref)
            if save_item(by_name.get(key) or by_name.get(Path(key).name)):
                return True

        for item in items:
            item_id = epub_item_id(item).lower()
            name = normalize_epub_ref(item.get_name()).lower()
            if ("cover" in item_id or "cover" in name or "封面" in name) and save_item(item):
                return True

        documents = ordered_epub_document_items(book, item_document_type)
        for index, document in enumerate(documents):
            name = normalize_epub_ref(document.get_name()).lower()
            if index > 4 and "cover" not in name and "封面" not in name:
                continue
            soup = BeautifulSoup(document.get_content(), "html.parser")
            for tag in soup.find_all(["img", "image"]):
                ref = tag.get("src") or tag.get("data-src") or tag.get("href") or tag.get("xlink:href")
                if not ref:
                    continue
                resolved = resolve_epub_ref(document.get_name(), ref)
                if save_item(by_name.get(resolved) or by_name.get(Path(resolved).name)):
                    return True

        best_item = best_epub_cover_candidate(item for item in items if is_epub_image_item(item))
        return save_item(best_item)

    def _parse_pdf(self, library_path: Path, source_path: Path, cover_path: Path) -> ParsedBook:
        try:
            import fitz
        except Exception as exc:
            raise ImportErrorWithHint("读取 PDF 需要安装 PyMuPDF。") from exc

        doc = fitz.open(str(library_path))
        metadata = doc.metadata or {}
        title = metadata.get("title") or library_path.stem
        author = metadata.get("author") or "未知作者"
        chapters: list[dict[str, Any]] = []
        self._save_pdf_cover_from_doc(doc, cover_path)
        for index in range(doc.page_count):
            page = doc.load_page(index)
            text = normalize_text(page.get_text("text") or "")
            chapters.append(
                {
                    "idx": index,
                    "title": f"第 {index + 1} 页",
                    "content": text or "此页没有可提取文本，请使用 PDF 原版页面模式阅读。",
                    "locator": str(index),
                }
            )
        doc.close()
        if not chapters:
            chapters = [{"idx": 0, "title": "PDF", "content": "空 PDF 或无法解析。", "locator": "0"}]
        return ParsedBook(
            self._base_book(title, author, "PDF", source_path, library_path, cover_path),
            chapters,
        )

    def _extract_pdf_cover(self, library_path: Path, cover_path: Path) -> bool:
        try:
            import fitz
        except Exception as exc:
            raise ImportErrorWithHint("读取 PDF 需要安装 PyMuPDF。") from exc
        doc = fitz.open(str(library_path))
        try:
            return self._save_pdf_cover_from_doc(doc, cover_path)
        finally:
            doc.close()

    def _save_pdf_cover_from_doc(self, doc: Any, cover_path: Path) -> bool:
        if not doc.page_count:
            return False
        import fitz

        page = doc.load_page(0)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(0.35, 0.35), alpha=False)
        cover_path.parent.mkdir(parents=True, exist_ok=True)
        pixmap.save(str(cover_path))
        return cover_path.exists() and cover_path.stat().st_size > 0

    def _parse_unsupported(self, library_path: Path, source_path: Path, cover_path: Path) -> ParsedBook:
        fmt = library_path.suffix.lstrip(".").upper()
        title = library_path.stem
        create_placeholder_cover(title, fmt, cover_path)
        chapters = [
            {
                "idx": 0,
                "title": "暂不支持直接阅读",
                "content": f"{fmt} 已加入书库，但首版不能直接解析。请先转换为 EPUB、PDF 或 TXT。",
                "locator": "unsupported",
            }
        ]
        return ParsedBook(
            self._base_book(title, fmt, fmt, source_path, library_path, cover_path, status="unsupported"),
            chapters,
        )


def read_text_guess(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def epub_parse_setting_key(book_id: int) -> str:
    return f"epub_parse_fingerprint:{book_id}"


def cover_extraction_setting_key(book_id: int) -> str:
    return f"cover_extraction_fingerprint:{book_id}"


def cover_source_setting_key(book_id: int) -> str:
    return f"cover_source:{book_id}"


def epub_parse_fingerprint(library_path: Path) -> str:
    try:
        stat = library_path.stat()
        return f"{EPUB_PARSE_VERSION}:{stat.st_size}:{stat.st_mtime_ns}"
    except OSError:
        return EPUB_PARSE_VERSION


def cover_extraction_fingerprint(library_path: str | Path) -> str:
    path = Path(library_path)
    try:
        stat = path.stat()
        return f"{COVER_EXTRACTION_VERSION}:{stat.st_size}:{stat.st_mtime_ns}"
    except OSError:
        return COVER_EXTRACTION_VERSION


def ordered_epub_document_items(book: Any, item_document_type: int) -> list[Any]:
    ordered: list[Any] = []
    seen: set[str] = set()

    for entry in getattr(book, "spine", []) or []:
        idref = entry[0] if isinstance(entry, (tuple, list)) else entry
        if not idref:
            continue
        item = book.get_item_with_id(str(idref))
        if item is None or item.get_type() != item_document_type:
            continue
        name = normalize_epub_ref(item.get_name())
        if name in seen:
            continue
        seen.add(name)
        ordered.append(item)

    for item in book.get_items_of_type(item_document_type):
        name = normalize_epub_ref(item.get_name())
        if name in seen:
            continue
        seen.add(name)
        ordered.append(item)

    return ordered


def epub_toc_title_map(book: Any) -> dict[str, str]:
    titles: dict[str, str] = {}

    def walk(items: Any) -> None:
        for item in items or []:
            if isinstance(item, (list, tuple)) and not hasattr(item, "href"):
                walk(item)
                continue

            href = getattr(item, "href", None)
            title = normalize_text(str(getattr(item, "title", "") or ""))
            if href and title:
                key = normalize_epub_ref(str(href))
                titles.setdefault(key, title)

            subitems = getattr(item, "subitems", None)
            if subitems:
                walk(subitems)

    walk(getattr(book, "toc", []) or [])
    return titles


def normalize_epub_ref(value: str) -> str:
    return unquote((value or "").split("#", 1)[0].replace("\\", "/").lstrip("./"))


def resolve_epub_ref(base_name: str, ref: str) -> str:
    ref = normalize_epub_ref(ref)
    if not ref or ref.startswith(("http://", "https://", "file:", "data:")):
        return ref
    base_dir = Path(normalize_epub_ref(base_name)).parent
    parts: list[str] = []
    for part in (base_dir / ref).as_posix().split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def rewrite_epub_image_sources(soup: Any, chapter_name: str, asset_map: dict[str, str]) -> None:
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or img.get("href")
        if not src:
            continue
        resolved = resolve_epub_ref(chapter_name, src)
        uri = asset_map.get(resolved) or asset_map.get(Path(resolved).name) or asset_map.get(normalize_epub_ref(src))
        if uri:
            img["src"] = uri
            img["style"] = "max-width: 100%; height: auto; display: block; margin: 1em auto;"
    for image in soup.find_all("image"):
        href = image.get("href") or image.get("xlink:href")
        if not href:
            continue
        resolved = resolve_epub_ref(chapter_name, href)
        uri = asset_map.get(resolved) or asset_map.get(Path(resolved).name)
        if uri:
            image["href"] = uri
            image["xlink:href"] = uri


def strip_images_from_html(content: str) -> str:
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(content, "html.parser")
        for tag in soup.find_all(["img", "image", "svg"]):
            tag.decompose()
        return normalize_text(html.unescape(soup.get_text("\n", strip=True)))
    except Exception:
        return normalize_text(re.sub(r"<[^>]+>", "", content))


def save_cover_image_file(source: str | Path, output: str | Path) -> bool:
    return save_cover_image_bytes(Path(source).read_bytes(), Path(output))


def save_cover_image_bytes(data: bytes, output: str | Path) -> bool:
    output = Path(output)
    if not data:
        return False
    try:
        from PIL import Image, ImageOps

        with Image.open(BytesIO(data)) as source:
            image = ImageOps.exif_transpose(source)
            image.thumbnail((900, 1300), Image.Resampling.LANCZOS)
            if image.mode not in {"RGB", "RGBA"}:
                image = image.convert("RGB")
            output.parent.mkdir(parents=True, exist_ok=True)
            image.save(output, "PNG")
        return output.exists() and output.stat().st_size > 0
    except Exception:
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(data)
            return output.exists() and output.stat().st_size > 0
        except Exception:
            return False


def is_epub_image_item(item: Any) -> bool:
    media_type = getattr(item, "media_type", "") or ""
    try:
        name = item.get_name()
    except Exception:
        name = ""
    return media_type.startswith("image/") or Path(name).suffix.lower() in IMAGE_EXTENSIONS


def epub_item_id(item: Any) -> str:
    getter = getattr(item, "get_id", None)
    if callable(getter):
        try:
            value = getter()
            if value:
                return str(value)
        except Exception:
            pass
    for attr in ("id", "item_id", "uid"):
        value = getattr(item, attr, "")
        if value:
            return str(value)
    return ""


def epub_item_properties(item: Any) -> str:
    value = getattr(item, "properties", "")
    if isinstance(value, (list, tuple, set)):
        return " ".join(str(part) for part in value)
    return str(value or "")


def epub_cover_metadata_refs(book: Any) -> list[str]:
    refs: list[str] = []
    try:
        metadata = book.get_metadata("OPF", "cover") or []
    except Exception:
        metadata = []
    for value, attrs in metadata:
        if isinstance(attrs, dict):
            refs.extend(str(attrs[key]) for key in ("content", "id", "href") if attrs.get(key))
        if value:
            refs.append(str(value))
    return [ref for ref in refs if ref]


def best_epub_cover_candidate(items: Any) -> Any | None:
    best_item = None
    best_score = -1
    for item in items:
        score = 1
        name = normalize_epub_ref(item.get_name()).lower()
        item_id = epub_item_id(item).lower()
        if "cover" in name or "cover" in item_id or "封面" in name:
            score += 10_000_000
        try:
            from PIL import Image

            with Image.open(BytesIO(item.get_content())) as image:
                width, height = image.size
            area = width * height
            score += area
            if height >= width:
                score += area // 3
        except Exception:
            pass
        if score > best_score:
            best_score = score
            best_item = item
    return best_item


def split_txt_chapters(text: str) -> list[dict[str, Any]]:
    normalized = normalize_text(text)
    if not normalized:
        return [{"idx": 0, "title": "正文", "content": "", "locator": "0"}]

    pattern = re.compile(
        r"(?m)^(第[零〇一二两三四五六七八九十百千万\d]+[章节回卷部篇].{0,60}|Chapter\s+\d+.{0,60}|\d+[\.、]\s*.{1,60})$",
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(normalized))
    chapters: list[dict[str, Any]] = []
    if len(matches) >= 2:
        if matches[0].start() > 0:
            preface = normalized[: matches[0].start()].strip()
            if preface:
                chapters.append({"idx": len(chapters), "title": "序章", "content": preface, "locator": "0"})
        for i, match in enumerate(matches):
            start = match.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(normalized)
            block = normalized[start:end].strip()
            title = match.group(1).strip()
            chapters.append(
                {
                    "idx": len(chapters),
                    "title": title[:120],
                    "content": block,
                    "locator": str(len(chapters)),
                }
            )
    else:
        chunk_size = 9000
        for start in range(0, len(normalized), chunk_size):
            chunk = normalized[start : start + chunk_size].strip()
            chapters.append(
                {
                    "idx": len(chapters),
                    "title": f"第 {len(chapters) + 1} 段",
                    "content": chunk,
                    "locator": str(len(chapters)),
                }
            )
    return chapters or [{"idx": 0, "title": "正文", "content": normalized, "locator": "0"}]


def _safe_stem(stem: str) -> str:
    safe = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", stem, flags=re.UNICODE).strip("._")
    digest = hashlib.sha1(stem.encode("utf-8", errors="ignore")).hexdigest()[:8]
    return f"{safe[:36] or 'book'}_{digest}"


def _safe_asset_path(name: str) -> Path:
    clean = normalize_epub_ref(name)
    parts = []
    for part in clean.split("/"):
        if not part or part in {".", ".."}:
            continue
        parts.append(re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", part, flags=re.UNICODE))
    return Path(*parts) if parts else Path(f"asset_{uuid.uuid4().hex}")


def create_placeholder_cover(title: str, author: str, output: Path) -> None:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        output.write_bytes(b"")
        return

    output.parent.mkdir(parents=True, exist_ok=True)
    width, height = 420, 600
    image = Image.new("RGB", (width, height), "#eef3f8")
    draw = ImageDraw.Draw(image)
    for y in range(height):
        r = 238 - int(y * 20 / height)
        g = 243 - int(y * 12 / height)
        b = 248
        draw.line([(0, y), (width, y)], fill=(r, g, b))
    try:
        title_font = ImageFont.truetype("msyh.ttc", 34)
        author_font = ImageFont.truetype("msyh.ttc", 22)
    except Exception:
        title_font = ImageFont.load_default()
        author_font = ImageFont.load_default()
    draw.rounded_rectangle((28, 28, width - 28, height - 28), radius=28, outline="#c7d3df", width=3)
    lines = wrap_text(title or "未知书名", 10, 5)
    y = 190
    for line in lines:
        box = draw.textbbox((0, 0), line, font=title_font)
        draw.text(((width - (box[2] - box[0])) / 2, y), line, fill="#223248", font=title_font)
        y += 48
    author_line = (author or "未知作者")[:22]
    box = draw.textbbox((0, 0), author_line, font=author_font)
    draw.text(((width - (box[2] - box[0])) / 2, height - 118), author_line, fill="#5f7188", font=author_font)
    image.save(output, "PNG")


def wrap_text(text: str, width: int, max_lines: int) -> list[str]:
    chars = list(text.strip())
    lines = ["".join(chars[i : i + width]) for i in range(0, len(chars), width)]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip("…") + "…"
    return lines or ["未知书名"]
