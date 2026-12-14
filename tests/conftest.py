"""Shared fixtures.

The app reads its configuration from environment variables at import time
(modules/constants.py, modules/datas.py), so the environment is fixed here,
before any `modules` import. Tests then get:

- a fresh SQLite schema per test (`app` fixture),
- `constants.book_path` pointing at a per-test temp dir (`book_path`),
- cookie sessions instead of Redis,
- a fake qBittorrent client (`qbt`) and a fake `requests` (`http`) in downloader.
"""
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="book_manager_tests_"))
(_TMP / "data").mkdir()

for key in list(os.environ):
    if key.startswith(("MYSQL_", "POSTGRES_")):
        del os.environ[key]
os.environ["DATA_PATH"] = str(_TMP / "data")
os.environ["BOOK_PATH"] = str(_TMP / "books")
os.environ.pop("SEED_PATH", None)
os.environ.pop("DOWNLOAD_AUTH", None)
os.environ["ADMIN_KEY"] = "test-admin-key"
sys.path.insert(0, str(ROOT))

import bencodepy  # noqa: E402
from flask.sessions import SecureCookieSessionInterface  # noqa: E402
from PIL import Image  # noqa: E402
from qbittorrentapi import TorrentState  # noqa: E402

from modules import api, constants, datas, downloader, login, route, server  # noqa: E402,F401

ADMIN_KEY = "test-admin-key"


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TMP, ignore_errors=True)


# ---------------------------------------------------------------- fakes


class FakeTorrent:
    def __init__(self, client, torrent_hash, state="downloading", save_path=""):
        self._client = client
        self.hash = torrent_hash.lower()  # qBittorrent reports lowercase hashes
        self._torrent_hash = self.hash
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
        if self.add_result == "Ok.":
            h = downloader.calculate_torrent_hash(torrent_files)
            self.add(h).save_path = save_path
        return self.add_result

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
    """Stands in for `requests` inside modules.downloader. Routes are (METHOD, url) -> FakeResponse."""
    exceptions = __import__("requests").exceptions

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
    book = datas.Book(uid=uid, title=title, dirname=dirname or f"{uid}_dir", completed=completed,
                      source=source, torrent_hash=torrent_hash)
    datas.db.session.add(book)
    datas.db.session.commit()
    return book


# ---------------------------------------------------------------- fixtures


@pytest.fixture
def app(monkeypatch, tmp_path):
    flask_app = server.app
    flask_app.config["TESTING"] = True
    monkeypatch.setattr(flask_app, "session_interface", SecureCookieSessionInterface())
    monkeypatch.setattr(constants, "admin_key", ADMIN_KEY)
    with flask_app.app_context():
        datas.db.drop_all()
        datas.db.create_all()
        yield flask_app
        datas.db.session.remove()


@pytest.fixture
def book_path(monkeypatch, tmp_path):
    path = tmp_path / "books"
    path.mkdir()
    monkeypatch.setattr(constants, "book_path", path)
    return path


@pytest.fixture
def qbt(monkeypatch):
    fake = FakeQbt()
    monkeypatch.setattr(downloader, "qbt_client", fake)
    downloader.stalled_cnt.clear()
    yield fake
    downloader.stalled_cnt.clear()


@pytest.fixture
def http(monkeypatch):
    fake = FakeHttp()
    monkeypatch.setattr(downloader, "requests", fake)
    return fake


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def user_client(app):
    login.create_user("reader", "reader-pw")
    c = app.test_client()
    assert c.post("/api/login", data={"username": "reader", "password": "reader-pw"}).status_code == 200
    return c


@pytest.fixture
def admin_client(app):
    login.create_user("boss", "boss-pw", is_admin=True)
    c = app.test_client()
    assert c.post("/api/login", data={"username": "boss", "password": "boss-pw"}).status_code == 200
    return c
