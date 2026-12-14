import io

import pytest

from conftest import ADMIN_KEY, add_book, make_book_dir, make_torrent
from modules.extensions import db
from modules.models import Book, Status
from modules.torrents import calculate_torrent_hash


def index_uids(c, **params):
    res = c.get("/api/index", query_string=params)
    assert res.status_code == 200
    return [b["uid"] for b in res.get_json()["books"]]


# ---------------------------------------------------------------- GET /api/index


class TestIndex:
    def test_newest_first_and_counts(self, user_client):
        for i in range(3):
            add_book(uid=f"b{i}")
        add_book(uid="pending", completed=False)
        db.session.add(Book(uid="d1", title="", ready=False, status=Status.QUEUED, link="l", auth="a"))
        db.session.commit()
        data = user_client.get("/api/index").get_json()
        assert [b["uid"] for b in data["books"]] == ["b2", "b1", "b0"]
        assert (data["length"], data["total"], data["downloads"], data["download_infos"]) == (3, 3, 1, 1)

    def test_pagination(self, user_client):
        for i in range(5):
            add_book(uid=f"b{i}")
        assert index_uids(user_client, begin=2, count=2) == ["b3", "b2"]
        assert index_uids(user_client, begin=5, count=10) == ["b0"]
        assert index_uids(user_client, begin=6, count=10) == []

    @pytest.mark.parametrize("params", [{"begin": 0}, {"count": 0}, {"count": 101}])
    def test_invalid_params(self, user_client, params):
        assert user_client.get("/api/index", query_string=params).status_code == 400


# ---------------------------------------------------------------- GET /api/book


class TestGetBook:
    def test_files_sorted_numerically(self, user_client, book_path):
        make_book_dir(book_path, "b1_dir", files=("10.jpg", "2.jpg", "1.png"))
        (book_path / "b1_dir" / "icon.ico").write_bytes(b"x")
        (book_path / "b1_dir" / "notes.txt").write_text("x")
        add_book(uid="b1", title="T", source="https://example.com/g/1/")
        data = user_client.get("/api/book", query_string={"uid": "b1"}).get_json()
        assert data["files"] == ["1.png", "2.jpg", "10.jpg"]
        assert (data["title"], data["dirname"], data["source"]) == ("T", "b1_dir", "https://example.com/g/1/")

    def test_non_numeric_names_still_listed(self, user_client, book_path):
        make_book_dir(book_path, "b1_dir", files=("a.jpg", "b.jpg"))
        add_book(uid="b1")
        data = user_client.get("/api/book", query_string={"uid": "b1"}).get_json()
        assert sorted(data["files"]) == ["a.jpg", "b.jpg"]

    def test_unknown_or_incomplete_book_404(self, user_client, book_path):
        add_book(uid="pending", completed=False)
        assert user_client.get("/api/book", query_string={"uid": "nope"}).status_code == 404
        assert user_client.get("/api/book", query_string={"uid": "pending"}).status_code == 404


# ---------------------------------------------------------------- POST /api/book (torrent upload)


def upload(c, uid="b1", torrent=None, **extra):
    data = {"uid": uid, "file": (io.BytesIO(torrent or make_torrent()), "x.torrent"), **extra}
    return c.post("/api/book", data=data, content_type="multipart/form-data")


class TestUpload:
    def test_requires_admin(self, client, qbt, book_path):
        assert upload(client).status_code == 403
        assert upload(client, admin_key="bad").status_code == 403
        assert not qbt.torrents

    def test_starts_download(self, client, qbt, book_path):
        torrent = make_torrent(name="Torrent Name")
        assert upload(client, torrent=torrent, admin_key=ADMIN_KEY, source="src").status_code == 200
        book = Book.query.filter_by(uid="b1").one()
        assert (book.ready, book.status) == (False, Status.DOWNLOADING)
        assert book.title == "Torrent Name"  # taken from the torrent when no title is given
        assert book.dirname.startswith("b1_")
        assert book.torrent_hash == calculate_torrent_hash(torrent)
        added = qbt.torrents[book.torrent_hash.lower()]
        assert added.save_path.replace("\\", "/") == f"/downloads/{book.dirname}"

    def test_reupload_replaces_completed_book(self, client, qbt, book_path):
        old_dir = make_book_dir(book_path, "b1_old")
        add_book(uid="b1", dirname="b1_old")
        assert upload(client, admin_key=ADMIN_KEY, title="New").status_code == 200
        assert not old_dir.exists()
        book = Book.query.filter_by(uid="b1").one()
        assert (book.title, book.ready) == ("New", False)

    def test_reupload_replaces_pending_torrent(self, client, qbt, book_path):
        qbt.add("OLDHASH")
        add_book(uid="b1", completed=False, torrent_hash="OLDHASH")
        assert upload(client, admin_key=ADMIN_KEY).status_code == 200
        assert "oldhash" in qbt.deleted


# ---------------------------------------------------------------- PUT / DELETE / pull / prepare


class TestMigrate:
    def test_registers_existing_dir(self, client, book_path):
        make_book_dir(book_path, "legacy")
        res = client.put("/api/book", data={"uid": "u", "title": "T", "dirname": "legacy", "admin_key": ADMIN_KEY})
        assert res.status_code == 200
        book = Book.query.filter_by(uid="u").one()
        assert (book.ready, book.status, book.torrent_hash) == (True, Status.COMPLETED, "UNKNOWN")

    def test_missing_dir_and_duplicate(self, client, book_path):
        args = {"uid": "u", "title": "T", "dirname": "legacy", "admin_key": ADMIN_KEY}
        assert client.put("/api/book", data=args).status_code == 404
        make_book_dir(book_path, "legacy")
        assert client.put("/api/book", data=args).status_code == 200
        assert client.put("/api/book", data=args).status_code == 409


def test_delete_removes_dir_and_row(client, book_path):
    d = make_book_dir(book_path, "b1_dir")
    add_book(uid="b1")
    assert client.delete("/api/book", data={"uid": "b1"}).status_code == 403
    assert client.delete("/api/book", data={"uid": "b1", "admin_key": ADMIN_KEY}).status_code == 200
    assert not d.exists()
    assert Book.query.count() == 0
    assert client.delete("/api/book", data={"uid": "b1", "admin_key": ADMIN_KEY}).status_code == 404


def test_pull_moves_book_to_top(user_client, book_path):
    for i in range(3):
        add_book(uid=f"b{i}")
    res = user_client.post("/api/book/pull", data={"uid": "b0", "admin_key": ADMIN_KEY})
    assert res.status_code == 200
    assert index_uids(user_client) == ["b0", "b2", "b1"]


def test_prepare_queues_download_and_keeps_old_book(client, qbt, book_path):
    old_dir = make_book_dir(book_path, "b1_old")
    add_book(uid="b1", dirname="b1_old")
    res = client.post("/api/book/prepare", data={
        "uid": "b1", "link": "https://dl.invalid/api", "auth": "tok", "admin_key": ADMIN_KEY})
    assert res.status_code == 200
    # the old copy is only replaced once the download actually starts (see test_downloader)
    assert old_dir.exists()
    book = Book.query.filter_by(uid="b1").one()
    assert (book.ready, book.status, book.dirname) == (True, Status.QUEUED, "b1_old")
    assert (book.link, book.auth) == ("https://dl.invalid/api", "tok")


def test_queued_redownload_stays_listed(user_client, qbt, book_path):
    make_book_dir(book_path, "b1_old")
    add_book(uid="b1", dirname="b1_old")
    res = user_client.post("/api/book/prepare", data={
        "uid": "b1", "link": "https://dl.invalid/api", "auth": "tok", "admin_key": ADMIN_KEY})
    assert res.status_code == 200
    data = user_client.get("/api/index").get_json()
    assert [b["uid"] for b in data["books"]] == ["b1"]
    assert (data["downloads"], data["download_infos"]) == (0, 1)
    assert user_client.get("/api/book", query_string={"uid": "b1"}).status_code == 200


def test_prepare_drops_running_torrent(client, qbt, book_path):
    qbt.add("AAAA", state="downloading")
    add_book(uid="b1", completed=False, torrent_hash="AAAA")
    client.post("/api/book/prepare", data={"uid": "b1", "link": "l", "auth": "a", "admin_key": ADMIN_KEY})
    book = Book.query.filter_by(uid="b1").one()
    assert "aaaa" in qbt.deleted
    assert (book.status, book.torrent_hash, book.dirname) == (Status.QUEUED, None, None)
