"""Starting and queueing downloads. Functions here only flush; the caller commits."""
import math
import time
import uuid

from flask import current_app
from loguru import logger

from . import library, qbt
from .extensions import db
from .models import Book, Download
from .torrents import calculate_torrent_hash, extract_torrent_title


def new_dirname(uid: str) -> str:
    return f"{uid}_{uuid.uuid4().hex}"


def start_download(file_content: bytes, title: str | None, uid: str, dirname: str, source: str | None) -> bool:
    """Add a torrent to qBittorrent and record its Book. Returns False if qBittorrent refused it.

    Raises ValueError if file_content is not a valid torrent. An existing book with the same uid is
    replaced, but a completed one is only removed after the new torrent has been accepted.
    """
    hash_val = calculate_torrent_hash(file_content)  # also validates the torrent before touching anything
    if not title:
        title = extract_torrent_title(file_content)
    client = qbt.client()
    old = Book.query.filter_by(uid=uid).first()
    if old and not old.completed:
        # Nothing usable is lost, and it must go first in case the new torrent has the same hash.
        try:
            client.torrents_delete(delete_files=True, hashes=old.torrent_hash)
        except Exception:
            logger.exception(f"Error deleting old torrent for {old.title} - {uid}")
    save_path = str(current_app.config["QBT_BOOK_PATH"] / dirname)
    res = client.torrents_add(torrent_files=file_content, save_path=save_path)
    if res != "Ok.":
        logger.error(f"Failed to add torrent for {title} - {uid}: {res}")
        return False
    if old:
        if old.completed:
            library.remove_files(old)
        db.session.delete(old)
        db.session.flush()
    seed_path = current_app.config["SEED_PATH"]
    if seed_path is not None:
        (seed_path / f"{uid}.torrent").write_bytes(file_content)
    db.session.add(Book(uid=uid, title=title, dirname=dirname, completed=False, source=source, torrent_hash=hash_val))
    db.session.flush()
    logger.debug(f"Started download {title} - {uid} ({hash_val})")
    return True


def prepare_download(title: str | None, uid: str, dirname: str, source: str | None, auth: str, link: str):
    """Queue a download whose torrent is fetched later by the worker (jobs.scan_downloads).

    An existing Book with this uid stays until start_download() replaces it, so a failing
    download link never costs the old copy.
    """
    old = Download.query.filter_by(uid=uid).first()
    if old:
        db.session.delete(old)
        db.session.flush()
    db.session.add(Download(uid=uid, title=title or "", dirname=dirname, source=source, auth=auth, link=link,
                            wait=math.floor(time.time() - 10)))
    db.session.flush()
    logger.debug(f"Prepared download for {title} - {uid}, source: {source}")
