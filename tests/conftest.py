"""Shared fixtures.

Each test gets its own app from `create_app(config_dict)`: a fresh SQLite file, its own BOOK_PATH,
cookie sessions (no Redis), a fake qBittorrent client in `app.extensions["qbt"]` (`qbt` fixture) and a
fake `requests` inside `modules.fetch` (`http` fixture).
"""
import io
import sys
from pathlib import Path, PurePosixPath

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bencodepy  # noqa: E402
import requests  # noqa: E402
from PIL import Image  # noqa: E402
from qbittorrentapi import TorrentState  # noqa: E402

from modules import auth, create_app, fetch, jobs, qbt as qbt_module  # noqa: E402
from modules.extensions import db  # noqa: E402
from modules.downloads import prepare_download  # noqa: E402
from modules.models import Book, Status  # noqa: E402
from modules.torrents import calculate_torrent_hash  # noqa: E402

ADMIN_KEY = "test-admin-key"


# ---------------------------------------------------------------- fakes


class FakeTorrent:
    def __init__(self, client, torrent_hash, state="downloading", save_path=""):
        self._client = client
        self.hash = torrent_hash.lower()  # qBittorrent reports lowercase hashes
        self.state = state
        self.save_path = save_path

    @property
    def state_enum(self):
        return TorrentState(self.state)

    def delete(self, delete_files=False):
        self._client.deleted.append(self.hash)
        self._client.torrents.pop(self.hash, None)


class FakeQbt:
    def __init__(self):
        self.torrents: dict[str, FakeTorrent] = {}
        self.deleted: list[str] = []
        self.bottomed: list[str] = []
        self.add_result = "Ok."

    def add(self, torrent_hash, state="downloading"):
        t = FakeTorrent(self, torrent_hash, state)
        self.torrents[t.hash] = t
        return t

    def torrents_info(self, hashes=None, status_filter=None):
        items = list(self.torrents.values())
        if hashes is not None:
            items = [t for t in items if t.hash == hashes.lower()]
        if status_filter == "errored":
            items = [t for t in items if t.state in ("error", "missingFiles")]
        return items

    def torrents_add(self, torrent_files=None, save_path=None):
        """`add_result` is the reply: "Ok."/"Fails." (qBittorrent < 5.2), a TorrentsAddedMetadata (5.2+),
        or an exception to raise (5.2+ answers 409 when nothing was added)."""
        res = self.add_result
        if isinstance(res, Exception):
            raise res
        added = res == "Ok." if isinstance(res, str) else res.get("success_count", 0) > 0
        if added:
            self.add(calculate_torrent_hash(torrent_files)).save_path = save_path
        return res

    def torrents_delete(self, delete_files=False, hashes=None):
        t = self.torrents.get((hashes or "").lower())
        if t:
            t.delete()

    def torrents_bottom_priority(self, torrent_hashes=None):
        self.bottomed.append(torrent_hashes)


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, content=b"", text=None):
        self.status_code = status_code
        self._json = json_data
        self.content = content
        self.text = text if text is not None else (content.decode(errors="replace") if content else "")

    def json(self):
        if self._json is None:
            raise ValueError("response is not JSON")
        return self._json


class FakeHttp:
    """Stands in for `requests` inside modules.fetch. Routes are (METHOD, url) -> FakeResponse."""
    exceptions = requests.exceptions

    def __init__(self):
        self.routes: dict[tuple[str, str], FakeResponse] = {}
        self.calls: list[tuple[str, str, dict]] = []

    def _do(self, method, url, headers=None, **kwargs):
        self.calls.append((method, url, dict(headers or {})))
        if (method, url) not in self.routes:
            raise self.exceptions.ConnectionError(f"no fake route for {method} {url}")
        return self.routes[(method, url)]

    def get(self, url, headers=None, **kwargs):
        return self._do("GET", url, headers, **kwargs)

    def post(self, url, headers=None, **kwargs):
        return self._do("POST", url, headers, **kwargs)


# ---------------------------------------------------------------- helpers


def make_torrent(name="Some Book", files=("1.jpg",)) -> bytes:
    info = {
        b"name": name.encode(),
        b"piece length": 16384,
        b"pieces": b"\x00" * 20,
        b"files": [{b"length": 1, b"path": [f.encode()]} for f in files],
    }
    return bencodepy.encode({b"announce": b"http://tracker.invalid/announce", b"info": info})


def jpeg_bytes(color=(200, 50, 50)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buf, format="JPEG")
    return buf.getvalue()


def make_book_dir(root: Path, dirname: str, files=("1.jpg", "2.jpg"), inner: str | None = None) -> Path:
    """Create a book directory; with `inner`, files go into a nested dir as a finished torrent leaves them."""
    target = root / dirname / inner if inner else root / dirname
    target.mkdir(parents=True, exist_ok=True)
    for f in files:
        (target / f).write_bytes(jpeg_bytes())
    return root / dirname


def add_book(uid="b1", title="Book", dirname=None, completed=True, source="", torrent_hash="ABC123"):
    """completed=True: a ready book; completed=False: a not-ready book whose torrent is downloading."""
    book = Book(uid=uid, title=title, dirname=dirname or f"{uid}_dir", ready=completed,
                status=Status.COMPLETED if completed else Status.DOWNLOADING, source=source,
                torrent_hash=torrent_hash)
    db.session.add(book)
    db.session.commit()
    return book


def add_download(uid="d1", link="https://api.invalid/d1", wait=None):
    """Queue a download for uid (as /api/book/prepare does); `wait` overrides retry_at."""
    prepare_download(title="", uid=uid, source="", auth="tok", link=link)
    if wait is not None:
        get_book(uid).retry_at = wait
    db.session.commit()


def get_book(uid="b1"):
    return Book.query.filter_by(uid=uid).first()


# ---------------------------------------------------------------- fixtures


@pytest.fixture
def book_path(tmp_path):
    path = tmp_path / "books"
    path.mkdir()
    return path


@pytest.fixture
def config(tmp_path, book_path):
    (tmp_path / "data").mkdir()
    return {
        "TESTING": True,
        "SECRET_KEY": "test",
        "BOOK_PATH": book_path,
        "DATA_PATH": tmp_path / "data",
        "SEED_PATH": None,
        "QBT_BOOK_PATH": PurePosixPath("/downloads"),
        "QBT": {"host": "qbt.invalid", "port": 1, "username": "x", "password": "x"},
        "ADMIN_KEY": ADMIN_KEY,
        "DOWNLOAD_AUTH": None,
        "CLEAN_UNCOMPLETED": False,
        "ALLOW_SIGNUP": True,
        "SESSION_BACKEND": "cookie",
        "REDIS_HOST": "redis.invalid",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///" + str(tmp_path / "data" / "test.sqlite"),
    }


@pytest.fixture
def app(config):
    flask_app = create_app(config)
    with flask_app.app_context():
        db.create_all()
        yield flask_app
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def qbt(app):
    fake = FakeQbt()
    app.extensions[qbt_module.EXTENSION_KEY] = fake
    jobs.stalled_cnt.clear()
    yield fake
    jobs.stalled_cnt.clear()


@pytest.fixture
def http(monkeypatch):
    fake = FakeHttp()
    monkeypatch.setattr(fetch, "requests", fake)
    return fake


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def user_client(app):
    auth.create_user("reader", "reader-pw")
    c = app.test_client()
    assert c.post("/api/login", data={"username": "reader", "password": "reader-pw"}).status_code == 200
    return c


@pytest.fixture
def admin_client(app):
    auth.create_user("boss", "boss-pw", is_admin=True)
    c = app.test_client()
    assert c.post("/api/login", data={"username": "boss", "password": "boss-pw"}).status_code == 200
    return c
