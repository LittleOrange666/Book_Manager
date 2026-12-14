import hashlib
import io
import math
import os
import re
import shutil
import time
from collections import defaultdict
from typing import Literal
from zipfile import ZipFile

import bencodepy
import qbittorrentapi
import requests
from PIL import Image
from loguru import logger
from qbittorrentapi import TorrentState
from sqlalchemy.orm import Session

from . import datas, constants, server

conn_info = {
    "host": os.environ.get("WEBUI_HOST", "localhost"),
    "port": int(os.environ.get("WEBUI_PORT", "8082")),
    "username": os.environ.get("WEBUI_USER", "admin"),
    "password": os.environ.get("WEBUI_PASS", "adminmeow")
}
qbt_client = qbittorrentapi.Client(**conn_info)


def init():
    try:
        qbt_client.auth_log_in()
    except qbittorrentapi.LoginFailed as e:
        print(e)
        return False
    return True


def convert_to_ico(input_path, output_path, size=256):
    img = Image.open(input_path)
    img = img.convert("RGBA")
    img.thumbnail((size, size), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    x = (size - img.width) // 2
    y = (size - img.height) // 2
    canvas.paste(img, (x, y), img)
    canvas.save(output_path, format="ICO")
    logger.debug(f"created ico file from {input_path!r} to {output_path!r}")


def _inner_dir(path):
    """The directory whose contents should be lifted into the book dir, or None if files are already flat."""
    if (path / "TMP_DIR").is_dir():
        return path / "TMP_DIR"
    entries = list(path.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return None


def resolve(dbsession, uid):
    info = dbsession.query(datas.Book).filter_by(uid=uid).first()
    info.completed = True
    path = constants.book_path / info.dirname
    if path.is_dir():
        inner_dir = _inner_dir(path)
        if inner_dir is not None:
            for f in inner_dir.iterdir():
                shutil.move(str(f), str(path / f.name))
            inner_dir.rmdir()
        files = [f for f in path.iterdir() if f.suffix[1:].lower() in constants.exts]
        files.sort(key=lambda x: x.stem)
        if files:
            try:
                convert_to_ico(files[0], path / "icon.ico")
            except Exception:
                logger.exception(f"Failed to create icon for {info.title} - {uid}")
        else:
            logger.warning(f"No images found for {info.title} - {uid} in {path}")
    else:
        logger.warning(f"Book directory missing for {info.title} - {uid}: {path}")
    logger.info(f"Complete downloading {info.title} - {uid}")
    dbsession.add(info)

def do_download(download: datas.Download, dbsession) -> bool:
    auth = download.auth
    if os.getenv("DOWNLOAD_AUTH"):
        logger.info(f"Using environment variable for download auth.")
        auth = os.getenv("DOWNLOAD_AUTH")
    try:
        res = requests.post(download.link, headers={"Authorization": auth}, timeout=30)
        if res.status_code != 200:
            logger.info(f"Failed to download torrent info for {download.title} - {download.uid}: HTTP {res.status_code}")
            return False
    except requests.exceptions.RequestException:
        logger.exception(f"Network error while downloading torrent info for {download.title} - {download.uid}")
        return False
    try:
        url1 = res.json()["url"]
    except (ValueError, KeyError, TypeError):
        logger.warning(f"Unexpected torrent info response for {download.title} - {download.uid}: {res.text[:200]!r}")
        return False
    try:
        res2 = requests.get(url1, timeout=30)
        if res2.status_code != 200:
            logger.info(f"Failed to download torrent file for {download.title} - {download.uid}: HTTP {res2.status_code}")
            return False
    except requests.exceptions.RequestException:
        logger.exception(f"Network error while downloading torrent file for {download.title} - {download.uid}")
        return False
    return start_download(file_content=res2.content, title=download.title, uid=download.uid, dirname=download.dirname,
                          source=download.source, dbsession=dbsession)

Download_info = tuple[str,Literal["two_step","direct"],Literal["zip"]]

def force_download_info(source: str) -> Download_info | None:
    if re.match("https://nhentai.net/g/\\d+",source):
        idx = re.match("https://nhentai.net/g/(\\d+)",source).group(1)
        return f"https://nhentai.net/api/v2/galleries/{idx}/download?format=zip", "two_step", "zip"
    return None

def download_file(link: str, method: Literal["two_step","direct"]) -> bytes | None:
    headers = {}
    if os.getenv("DOWNLOAD_AUTH"):
        headers["Authorization"] = os.getenv("DOWNLOAD_AUTH")
    if method == "direct":
        try:
            res = requests.get(link,headers=headers, timeout=30)
            if res.status_code != 200:
                logger.info(f"Failed to download file from {link}: HTTP {res.status_code}")
                return None
            return res.content
        except Exception as e:
            logger.exception(f"Error downloading file from {link}: {e}")
            return None
    elif method == "two_step":
        try:
            res = requests.post(link,headers=headers, timeout=30)
            if res.status_code != 200:
                logger.info(f"Failed to download file info from {link}: HTTP {res.status_code}")
                return None
        except Exception as e:
            logger.exception(f"Error downloading file info from {link}: {e}")
            return None
        try:
            dat = res.json()
            url1 = dat["url"]
            # url1 is a third-party (CDN) URL: do not forward DOWNLOAD_AUTH to it.
            res2 = requests.get(url1, timeout=30)
            if res2.status_code != 200:
                logger.info(f"Failed to download file info from {url1}: HTTP {res2.status_code}")
                return None
            return res2.content
        except Exception as e:
            logger.exception(f"Error downloading file from {link}: {e}")
            return None
    return None

def save_to(content: bytes, file_format: Literal["zip"], target: str) -> bool:
    if file_format == "zip":
        try:
            with io.BytesIO(content) as buffer:
                with ZipFile(buffer) as zip_file:
                    os.makedirs(target, exist_ok=True)
                    zip_file.extractall(target)
        except Exception as e:
            logger.exception(f"Error extracting zip file: {e}")
            return False
        return True
    else:
        logger.error(f"Unsupported file format {file_format} for saving to {target}")
        return False

def force_download(book: datas.Book, dbsession) -> bool:
    info = force_download_info(book.source)
    if info is None:
        return False
    link, method, file_format = info
    logger.info(f"Trying to force download {book.title} - {book.uid} from {link} using method {method}")
    file_content = download_file(link, method)
    if file_content is None:
        return False
    logger.info(f"Successfully downloaded file for {book.title} - {book.uid} from {link}. Saving to disk.")
    if not save_to(file_content, file_format, str(constants.book_path / book.dirname / "TMP_DIR")):
        return False
    resolve(dbsession, book.uid)
    return True

"""
Value	Description
error	Some error occurred, applies to paused torrents
missingFiles	Torrent data files is missing
uploading	Torrent is being seeded and data is being transferred
pausedUP	Torrent is paused and has finished downloading
queuedUP	Queuing is enabled and torrent is queued for upload
stalledUP	Torrent is being seeded, but no connection were made
checkingUP	Torrent has finished downloading and is being checked
forcedUP	Torrent is forced to uploading and ignore queue limit
allocating	Torrent is allocating disk space for download
downloading	Torrent is being downloaded and data is being transferred
metaDL	Torrent has just started downloading and is fetching metadata
pausedDL	Torrent is paused and has NOT finished downloading
queuedDL	Queuing is enabled and torrent is queued for download
stalledDL	Torrent is being downloaded, but no connection were made
checkingDL	Same as checkingUP, but torrent has NOT finished downloading
forcedDL	Torrent is forced to downloading to ignore queue limit
checkingResumeData	Checking resume data on qBt startup
moving	Torrent is moving to another location
unknown	Unknown status
"""


def prune_missing_books(dbsession) -> int:
    """Delete completed Book rows whose directory is gone. Returns how many were removed.

    Skipped entirely when the library dir is missing or empty while books are recorded: that
    usually means the BOOK_PATH volume is not mounted, and pruning would wipe the whole library.
    """
    books = dbsession.query(datas.Book).filter_by(completed=True).all()
    root = constants.book_path
    if books and (not root.is_dir() or not any(root.iterdir())):
        logger.error(f"Book directory {root} is missing or empty but {len(books)} books are recorded; "
                     f"skipping cleanup. Is BOOK_PATH mounted?")
        return 0
    removed = 0
    for item in books:
        if not (root / item.dirname).is_dir():
            logger.info(f"Removing missing book record: {item.title} - {item.uid}")
            dbsession.delete(item)
            removed += 1
    return removed


stalled_cnt: dict[str, int] = defaultdict(int)
BREAK_THRESHOLD = 15

def init_clean(dbsession: Session):
    hs = []
    for book in dbsession.query(datas.Book).filter_by(completed=False).all():
        h = book.torrent_hash.lower()
        hs.append(h)
    hss = set(hs)
    for torrent in qbt_client.torrents_info():
        h = torrent._torrent_hash.lower()
        if h not in hss:
            logger.info(f"Found untracked torrent with hash {h}. Deleting.")
            torrent.delete()


def scan_torrents(dbsession: Session):
    uids = []
    cnt = 0
    has_queued = False
    rms = []
    hs = []
    for book in dbsession.query(datas.Book).filter_by(completed=False).all():
        h = book.torrent_hash
        hs.append(h.lower())
        cnt += 1
        try:
            torrents = qbt_client.torrents_info(hashes=h)
            if not torrents:
                logger.warning(f"No torrent found for {book.title} - {book.uid} with hash {h}. Marking as removed.")
                rms.append(book.uid)
                continue
            torrent = torrents[0]
            # is_complete also covers pausedUP/stoppedUP (qBittorrent set to stop when finished).
            if torrent.state_enum.is_complete:
                torrent.delete()
                uids.append(book.uid)
            elif torrent.state_enum is TorrentState.QUEUED_DOWNLOAD:
                has_queued = True
            if torrent.state_enum is TorrentState.STALLED_DOWNLOAD:
                stalled_cnt[h] += 1
            elif h in stalled_cnt:
                del stalled_cnt[h]
        except Exception as e:
            logger.exception(f"Error checking torrent status for {book.title} - {book.uid}: {e}")
    upd = False
    if not uids:
        if max(stalled_cnt.values(),default=0) >= BREAK_THRESHOLD:
            t = max(stalled_cnt.items(), key=lambda x: x[1])
            logger.warning(f"Detected stalled torrents with hash {t[0]} for {t[1]} consecutive checks. Try force download.")
            suc = False
            try:
                res = force_download(dbsession.query(datas.Book).filter_by(torrent_hash=t[0]).first(), dbsession)
                if res:
                    logger.info(f"Force download succeeded for torrent with hash {t[0]}.")
                    suc = True
                    upd = True
                    torrents = qbt_client.torrents_info(hashes=t[0])
                    if torrents:
                        torrents[0].delete()
                        logger.info(f"Deleted stalled torrent with hash {t[0]} after successful force download.")
                else:
                    logger.warning(f"Force download failed for torrent with hash {t[0]}. Will try again later.")
            except Exception as e:
                logger.exception(f"Error force downloading torrent with hash {t[0]}: {e}")
            if not suc and has_queued:
                logger.info(f"Moving stalled torrent with hash {t[0]} to bottom of queue.")
                try:
                    qbt_client.torrents_bottom_priority(torrent_hashes=t[0])
                except Exception as e:
                    logger.exception(f"Error moving stalled torrent with hash {t[0]} to bottom of queue: {e}")
            stalled_cnt.clear()
        else:
            hss = set(hs)
            for torrent in qbt_client.torrents_info():
                h = torrent._torrent_hash.lower()
                if h not in hss:
                    logger.info(f"Found untracked torrent with hash {h}. Deleting.")
                    torrent.delete()
    for uid in uids:
        cnt -= 1
        # The torrent is already gone from qBittorrent: never let one book abort (and roll back) the whole scan.
        try:
            resolve(dbsession, uid)
        except Exception:
            logger.exception(f"Error resolving finished book {uid}; keeping it as completed")
            book = dbsession.query(datas.Book).filter_by(uid=uid).first()
            if book:
                book.completed = True
    for torrent in qbt_client.torrents_info(status_filter="errored"):
        logger.warning(f"Detected errored torrent with hash {torrent.hash}. Marking as deleted.")
        torrent.delete()
        # DB hashes are uppercase (calculate_torrent_hash); qBittorrent reports lowercase.
        book = dbsession.query(datas.Book).filter_by(torrent_hash=torrent.hash.upper()).first()
        if book and book.uid not in rms:
            logger.warning(f"Found book record for errored torrent {book.title} - {book.uid}. Marking as removed.")
            rms.append(book.uid)
    for uid in rms:
        cnt -= 1
        dbsession.delete(dbsession.query(datas.Book).filter_by(uid=uid).first())
    if uids or upd or rms:
        if cnt > 0:
            logger.info(f"{cnt} downloads remaining.")
        else:
            logger.info("All downloads completed.")


def scan_downloads(dbsession: Session):
    nxt = math.floor(time.time() + 60)
    cur = math.floor(time.time())
    uids = []
    cnt = 0
    bad = False
    for download in dbsession.query(datas.Download).all():
        cnt += 1
        if download.wait > cur:
            bad = True
            continue
        if bad:
            continue
        try:
            with dbsession.begin_nested():  # undo partial DB changes if this download fails
                res = do_download(download, dbsession)
        except Exception:
            logger.exception(f"Error processing download {download.title} - {download.uid}")
            res = False
        if res:
            uids.append(download.uid)
        else:
            download.wait = nxt
            dbsession.add(download)
            bad = True
    for uid in uids:
        cnt -= 1
        dbsession.delete(dbsession.query(datas.Download).filter_by(uid=uid).first())
    if uids:
        if cnt > 0:
            logger.info(f"{cnt} download infos remaining.")
        else:
            logger.info("All download infos completed.")

def background_worker():
    with server.app.app_context():
        try:
            with datas.SessionContext() as dbsession:
                init_clean(dbsession)
        except Exception as e:
            logger.exception(f"Error init clean: {e}")
        while True:
            try:
                with datas.SessionContext() as dbsession:
                    scan_torrents(dbsession)
            except Exception as e:
                logger.exception(f"Error scanning torrents: {e}")
            try:
                with datas.SessionContext() as dbsession:
                    scan_downloads(dbsession)
            except Exception as e:
                logger.exception(f"Error scanning downloads: {e}")
            time.sleep(10)


def calculate_torrent_hash(torrent_bytes: bytes) -> str:
    try:
        torrent_data = bencodepy.decode(torrent_bytes)
        info_data = bencodepy.encode(torrent_data[b'info'])
        info_hash = hashlib.sha1(info_data).hexdigest().upper()
        return info_hash
    except Exception as e:
        raise ValueError(f"Failed to calculate torrent hash: {e}")


def extract_torrent_title(torrent_bytes):
    try:
        torrent_data = bencodepy.decode(torrent_bytes)
        info = torrent_data.get(b'info', {})
        title = info.get(b'name')
        if not title:
            raise ValueError("Torrent file does not contain a 'name' field.")
        return title.decode('utf-8')
    except bencodepy.exceptions.BencodeDecodeError as e:
        raise ValueError(f"Failed to decode torrent file: {e}")
    except Exception as e:
        raise ValueError(f"Error extracting title: {e}")


def start_download(file_content: bytes, title: str, uid: str, dirname: str, source: str, dbsession = None) -> bool:
    """Add a torrent and record its Book. Returns False if qBittorrent refused it.

    Raises ValueError if file_content is not a valid torrent. An existing book with the same uid is
    replaced, but a completed one is only removed after the new torrent has been accepted.
    """
    session = datas.db.session if dbsession is None else dbsession
    hash_val = calculate_torrent_hash(file_content)  # also validates the torrent before touching anything
    if not title:
        title = extract_torrent_title(file_content)
    old = session.query(datas.Book).filter_by(uid=uid).first()
    if old and not old.completed:
        # Nothing usable is lost, and it must go first in case the new torrent has the same hash.
        try:
            qbt_client.torrents_delete(delete_files=True, hashes=old.torrent_hash)
        except Exception as e:
            logger.exception(f"Error deleting old torrent for {old.title} - {uid}: {e}")
    res = qbt_client.torrents_add(torrent_files=file_content, save_path=str(constants.inner_book_path / dirname))
    if res != "Ok.":
        logger.error(f"Failed to add torrent for {title} - {uid}: {res}")
        return False
    if old:
        if old.completed:
            path = constants.book_path / old.dirname
            if path.is_dir():
                logger.info(f"Removing old one {old.title} - {uid}")
                shutil.rmtree(path)
        session.delete(old)
        session.flush()
    logger.debug(f"Torrent hash for {title} - {uid}: {hash_val}")
    if constants.seed_valid:
        filepath = constants.seed_path / f"{uid}.torrent"
        with open(filepath, "wb") as f:
            f.write(file_content)
        logger.debug(f"Saved torrent file to {filepath}")
    dat = datas.Book(uid=uid, title=title, dirname=dirname, completed=False, source=source, torrent_hash=hash_val)
    session.add(dat)
    if dbsession is None:
        datas.db.session.commit()
    else:
        session.flush()
    return True

def prepare_download(title: str, uid: str, dirname: str, source: str, auth: str, link: str):
    # An existing Book with this uid stays until start_download() replaces it, so a failing
    # download link never costs the old copy.
    old = datas.Download.query.filter_by(uid=uid).first()
    if old:
        datas.db.session.delete(old)
        datas.db.session.flush()
    logger.debug(f"Prepared download for {title} - {uid}, source: {source}")
    if title is None:
        title = ""
    dat = datas.Download(uid=uid, title=title, dirname=dirname, source=source, auth=auth, link=link,
                         wait=math.floor(time.time()-10))
    datas.db.session.add(dat)
    datas.db.session.commit()