"""Starting and queueing downloads. Functions here only flush; the caller commits."""
import time
import uuid

from flask import current_app
from loguru import logger

from . import library, qbt
from .extensions import db
from .models import Book, Status
from .torrents import calculate_torrent_hash, extract_torrent_title


def new_dirname(uid: str) -> str:
    return f"{uid}_{uuid.uuid4().hex}"


def _drop_running_torrent(book: Book):
    """Delete the book's in-progress torrent and its partial files (nothing readable is lost)."""
    if book.status != Status.DOWNLOADING or not book.torrent_hash:
        return
    try:
        qbt.client().torrents_delete(delete_files=True, hashes=book.torrent_hash)
    except Exception:
        logger.exception(f"Error deleting old torrent for {book.title} - {book.uid}")
    book.torrent_hash = None


def start_download(file_content: bytes, title: str | None, uid: str, source: str | None) -> bool:
    """Add a torrent to qBittorrent and point the uid's Book at it. Returns False if qBittorrent refused it.

    Raises ValueError if file_content is not a valid torrent. If the book has a readable copy, its
    files are only removed after the new torrent has been accepted.
    """
    hash_val = calculate_torrent_hash(file_content)  # also validates the torrent before touching anything
    if not title:
        title = extract_torrent_title(file_content)
    book = Book.query.filter_by(uid=uid).first()
    if book:
        # Must go first in case the new torrent has the same hash.
        _drop_running_torrent(book)
    dirname = new_dirname(uid)
    save_path = str(current_app.config["QBT_BOOK_PATH"] / dirname)
    res = qbt.client().torrents_add(torrent_files=file_content, save_path=save_path)
    if res != "Ok.":
        logger.error(f"Failed to add torrent for {title} - {uid}: {res}")
        return False
    if book is None:
        book = Book(uid=uid)
        db.session.add(book)
    elif book.ready:
        library.remove_files(book)
    book.title = title
    book.source = source
    book.dirname = dirname
    book.ready = False
    book.status = Status.DOWNLOADING
    book.torrent_hash = hash_val
    book.clear_job()
    seed_path = current_app.config["SEED_PATH"]
    if seed_path is not None:
        (seed_path / f"{uid}.torrent").write_bytes(file_content)
    db.session.flush()
    logger.debug(f"Started download {title} - {uid} ({hash_val})")
    return True


def prepare_download(title: str | None, uid: str, source: str | None, auth: str, link: str):
    """Queue a download whose torrent is fetched later by the worker (jobs.scan_downloads).

    A readable copy of the book stays readable until start_download() replaces it, so a failing
    download link never costs the old copy. An in-progress torrent for the uid is dropped.
    """
    now = int(time.time())
    book = Book.query.filter_by(uid=uid).first()
    if book is None:
        book = Book(uid=uid, title=title or "", ready=False)
        db.session.add(book)
    else:
        _drop_running_torrent(book)
        if not book.ready:
            book.dirname = None
        if title:
            book.title = title
    if source:
        book.source = source
    book.status = Status.QUEUED
    book.link = link
    book.auth = auth
    book.queued_at = now
    book.retry_at = now - 10
    db.session.flush()
    logger.debug(f"Prepared download for {title} - {uid}, source: {source}")
