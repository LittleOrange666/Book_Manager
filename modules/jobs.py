"""Background jobs: watch qBittorrent and the download queue. All run inside an app context and only
flush; `run_cycle` commits (or rolls back) once per job."""
import time
from collections import defaultdict
from pathlib import Path

from loguru import logger
from qbittorrentapi import TorrentState

from . import downloads, fetch, library, qbt
from .extensions import db
from .models import Book, Status

# Consecutive scans each torrent hash has been stalledDL (the worker is a single process).
stalled_cnt: dict[str, int] = defaultdict(int)
BREAK_THRESHOLD = 15
INTERVAL = 10


def force_download(book: Book) -> bool:
    """Fetch the whole book directly from its source site, bypassing BitTorrent."""
    info = fetch.direct_download_info(book.source)
    if info is None:
        return False
    link, method, file_format = info
    logger.info(f"Trying to force download {book.title} - {book.uid} from {link} using method {method}")
    content = fetch.download_file(link, method)
    if content is None:
        return False
    if file_format != "zip" or not library.extract_zip(content, library.book_dir(book) / library.TMP_DIR):
        return False
    library.finalize(book)
    return True


def delete_untracked_torrents():
    """Delete torrents in qBittorrent that no pending book refers to."""
    tracked = {b.torrent_hash.lower() for b in Book.query.filter_by(status=Status.DOWNLOADING).all() if b.torrent_hash}
    for torrent in qbt.client().torrents_info():
        h = torrent.hash.lower()
        if h not in tracked:
            logger.info(f"Found untracked torrent with hash {h}. Deleting.")
            torrent.delete()


def _try_unstick(has_queued: bool) -> bool:
    """Handle the longest-stalled torrent once it passes BREAK_THRESHOLD. Returns True if a book completed."""
    h, count = max(stalled_cnt.items(), key=lambda x: x[1])
    stalled_cnt.clear()
    client = qbt.client()
    logger.warning(f"Torrent {h} stalled for {count} consecutive checks. Trying force download.")
    book = Book.query.filter_by(torrent_hash=h).first()
    try:
        if book and force_download(book):
            logger.info(f"Force download succeeded for torrent {h}.")
            for torrent in client.torrents_info(hashes=h):
                torrent.delete()
            return True
        logger.warning(f"Force download failed for torrent {h}. Will try again later.")
    except Exception:
        logger.exception(f"Error force downloading torrent {h}")
    if has_queued:
        logger.info(f"Moving stalled torrent {h} to bottom of queue.")
        try:
            client.torrents_bottom_priority(torrent_hashes=h)
        except Exception:
            logger.exception(f"Error moving stalled torrent {h} to bottom of queue")
    return False


def scan_torrents():
    client = qbt.client()
    pending = Book.query.filter_by(status=Status.DOWNLOADING).all()
    finished: list[Book] = []
    removed: list[Book] = []
    has_queued = False
    for book in pending:
        h = book.torrent_hash
        try:
            torrents = client.torrents_info(hashes=h)
            if not torrents:
                logger.warning(f"No torrent found for {book.title} - {book.uid} with hash {h}. Removing.")
                removed.append(book)
                continue
            state = torrents[0].state_enum
            # is_complete also covers pausedUP/stoppedUP (qBittorrent set to stop when finished).
            if state.is_complete:
                torrents[0].delete()
                finished.append(book)
            elif state is TorrentState.QUEUED_DOWNLOAD:
                has_queued = True
            if state is TorrentState.STALLED_DOWNLOAD:
                stalled_cnt[h] += 1
            else:
                stalled_cnt.pop(h, None)
        except Exception:
            logger.exception(f"Error checking torrent status for {book.title} - {book.uid}")

    unstuck = False
    if not finished:
        if max(stalled_cnt.values(), default=0) >= BREAK_THRESHOLD:
            unstuck = _try_unstick(has_queued)
        else:
            delete_untracked_torrents()

    for book in finished:
        # The torrent is already gone from qBittorrent: never let one book abort (and roll back) the whole scan.
        try:
            library.finalize(book)
        except Exception:
            logger.exception(f"Error finalizing {book.uid}; marking it ready anyway")
            library.mark_ready(book)

    for torrent in client.torrents_info(status_filter="errored"):
        logger.warning(f"Detected errored torrent with hash {torrent.hash}. Deleting.")
        torrent.delete()
        # DB hashes are uppercase (calculate_torrent_hash); qBittorrent reports lowercase.
        book = Book.query.filter_by(torrent_hash=torrent.hash.upper()).first()
        if book and book not in removed:
            removed.append(book)
    for book in removed:
        db.session.delete(book)
    db.session.flush()

    if finished or unstuck or removed:
        remaining = Book.query.filter_by(status=Status.DOWNLOADING).count()
        logger.info(f"{remaining} downloads remaining." if remaining else "All downloads completed.")


def _process_download(book: Book) -> bool:
    content = fetch.fetch_torrent(book.link, book.auth)
    if content is None:
        return False
    return downloads.start_download(file_content=content, title=book.title, uid=book.uid, source=book.source)


def scan_downloads():
    """Fetch torrents for queued books, in queue order. A failure backs off 60s and blocks the rest."""
    now = int(time.time())
    done = 0
    queue = Book.query.filter_by(status=Status.QUEUED).order_by(Book.queued_at, Book.id).all()
    for book in queue:
        if book.retry_at is not None and book.retry_at > now:
            break
        try:
            with db.session.begin_nested():  # undo partial DB changes if this download fails
                ok = _process_download(book)
        except Exception:
            logger.exception(f"Error processing download {book.title} - {book.uid}")
            ok = False
        if not ok:
            book.retry_at = now + 60
            break
        done += 1
    db.session.flush()
    if done:
        remaining = Book.query.filter_by(status=Status.QUEUED).count()
        logger.info(f"{remaining} download infos remaining." if remaining else "All download infos completed.")


def clean_uncompleted():
    """CLEAN_UNCOMPLETED=true at startup: finish what is already done, drop every other pending download."""
    client = qbt.client()
    for book in Book.query.filter_by(status=Status.DOWNLOADING).all():
        try:
            torrents = client.torrents_info(hashes=book.torrent_hash)
            if torrents and torrents[0].state_enum.is_complete:
                client.torrents_delete(hashes=book.torrent_hash)
                library.finalize(book)
                continue
        except Exception:
            logger.exception(f"Error checking torrent status for {book.title} - {book.uid}")
        library.remove_files(book)
        if book.torrent_hash:
            try:
                client.torrents_delete(hashes=book.torrent_hash)
            except Exception:
                logger.exception(f"Error deleting uncompleted torrent for {book.title} - {book.uid}")
        logger.info(f"Removing uncompleted book record: {book.title} - {book.uid}")
        db.session.delete(book)
    for torrent in client.torrents_info():
        torrent.delete()


def run_cycle(job) -> bool:
    """Run one job in its own transaction. Returns False if it raised."""
    try:
        job()
        db.session.commit()
        return True
    except Exception:
        logger.exception(f"Error in {job.__name__}")
        db.session.rollback()
        return False
    finally:
        db.session.remove()


def run_forever(app, interval=INTERVAL, heartbeat: Path | None = None):
    """The worker loop. `heartbeat` is touched after every cycle (the container healthcheck reads its mtime)."""
    with app.app_context():
        run_cycle(delete_untracked_torrents)
        while True:
            run_cycle(scan_torrents)
            run_cycle(scan_downloads)
            if heartbeat is not None:
                heartbeat.touch()
            time.sleep(interval)
