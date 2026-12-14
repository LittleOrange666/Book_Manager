"""The on-disk book library: one directory per book under BOOK_PATH."""
import io
import shutil
from pathlib import Path
from zipfile import ZipFile

from flask import current_app
from loguru import logger
from PIL import Image

from .extensions import db
from .models import Book, Status

IMAGE_EXTS = ("jpg", "jpeg", "png", "gif", "webp")
TMP_DIR = "TMP_DIR"  # where force downloads are extracted before being lifted into the book dir


def root() -> Path:
    return current_app.config["BOOK_PATH"]


def book_dir(book: Book) -> Path:
    return root() / book.dirname


def images(path: Path) -> list[str]:
    """Image file names in reading order: numeric by stem, or directory order if any stem is not a number."""
    files = [f for f in path.iterdir() if f.suffix[1:].lower() in IMAGE_EXTS]
    try:
        files.sort(key=lambda x: int(x.stem))
    except ValueError:
        pass
    return [f.name for f in files]


def make_icon(input_path: Path, output_path: Path, size=256):
    img = Image.open(input_path).convert("RGBA")
    img.thumbnail((size, size), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(img, ((size - img.width) // 2, (size - img.height) // 2), img)
    canvas.save(output_path, format="ICO")


def _inner_dir(path: Path) -> Path | None:
    """The directory whose contents should be lifted into the book dir, or None if files are already flat."""
    if (path / TMP_DIR).is_dir():
        return path / TMP_DIR
    entries = list(path.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return None


def mark_ready(book: Book):
    book.ready = True
    book.status = Status.COMPLETED
    book.clear_job()


def finalize(book: Book):
    """Turn a finished download into a readable book: flatten the dir, make icon.ico, mark ready.

    Tolerates empty or missing directories (logged), so a finished torrent never gets stuck.
    """
    mark_ready(book)
    path = book_dir(book)
    if path.is_dir():
        inner_dir = _inner_dir(path)
        if inner_dir is not None:
            for f in inner_dir.iterdir():
                shutil.move(str(f), str(path / f.name))
            inner_dir.rmdir()
        files = sorted((f for f in path.iterdir() if f.suffix[1:].lower() in IMAGE_EXTS), key=lambda x: x.stem)
        if files:
            try:
                make_icon(files[0], path / "icon.ico")
            except Exception:
                logger.exception(f"Failed to create icon for {book.title} - {book.uid}")
        else:
            logger.warning(f"No images found for {book.title} - {book.uid} in {path}")
    else:
        logger.warning(f"Book directory missing for {book.title} - {book.uid}: {path}")
    logger.info(f"Complete downloading {book.title} - {book.uid}")


def extract_zip(content: bytes, target: Path) -> bool:
    try:
        with io.BytesIO(content) as buffer, ZipFile(buffer) as zip_file:
            target.mkdir(parents=True, exist_ok=True)
            zip_file.extractall(target)
    except Exception:
        logger.exception(f"Error extracting zip file into {target}")
        return False
    return True


def remove_files(book: Book):
    if not book.dirname:
        return
    path = book_dir(book)
    if path.is_dir():
        logger.info(f"Removing files of {book.title} - {book.uid}")
        shutil.rmtree(path)


def prune_missing_books() -> int:
    """Forget ready books whose directory is gone. Returns how many were affected.

    A book with no pending job is deleted; one queued for re-download just stops being ready.
    Skipped entirely when the library dir is missing or empty while books are recorded: that
    usually means the BOOK_PATH volume is not mounted, and pruning would wipe the whole library.
    """
    books = Book.query.filter_by(ready=True).all()
    base = root()
    if books and (not base.is_dir() or not any(base.iterdir())):
        logger.error(f"Book directory {base} is missing or empty but {len(books)} books are recorded; "
                     f"skipping cleanup. Is BOOK_PATH mounted?")
        return 0
    affected = 0
    for book in books:
        if book.dirname and book_dir(book).is_dir():
            continue
        affected += 1
        if book.status == Status.COMPLETED:
            logger.info(f"Removing missing book record: {book.title} - {book.uid}")
            db.session.delete(book)
        else:
            logger.info(f"Files of {book.title} - {book.uid} are gone; keeping its pending download")
            book.ready = False
            book.dirname = None
    return affected
