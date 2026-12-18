import io
import time
import zipfile

import pytest
from qbittorrentapi import Conflict409Error
from qbittorrentapi.torrents import TorrentsAddedMetadata

from conftest import (ADMIN_KEY, FakeResponse, add_book, add_download, get_book, jpeg_bytes, make_book_dir,
                      make_torrent)
from modules import downloads, fetch, jobs, library, models
from modules.extensions import db
from modules.models import Book, Status
from modules.torrents import calculate_torrent_hash, extract_torrent_title

NH_SOURCE = "https://nhentai.net/g/123/"
NH_LINK = "https://nhentai.net/api/v2/galleries/123/download?format=zip"


def zip_bytes(files=("1.jpg", "2.jpg")) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for f in files:
            z.writestr(f, jpeg_bytes())
    return buf.getvalue()


def scan(times=1):
    for _ in range(times):
        assert jobs.run_cycle(jobs.scan_torrents)


def scan_downloads():
    assert jobs.run_cycle(jobs.scan_downloads)


def listing(path):
    return sorted(p.name for p in path.iterdir())


# ---------------------------------------------------------------- torrent helpers / fetch


def test_torrent_hash_and_title():
    t = make_torrent(name="My Title")
    h = calculate_torrent_hash(t)
    assert len(h) == 40 and h == h.upper()
    assert extract_torrent_title(t) == "My Title"
    with pytest.raises(ValueError):
        calculate_torrent_hash(b"not a torrent")


def test_direct_download_info():
    assert fetch.direct_download_info(NH_SOURCE) == (NH_LINK, "two_step", "zip")
    assert fetch.direct_download_info("https://example.com/x") is None
    assert fetch.direct_download_info(None) is None


def test_two_step_download_keeps_auth_on_first_request_only(app, http):
    app.config["DOWNLOAD_AUTH"] = "secret"
    http.routes[("POST", NH_LINK)] = FakeResponse(json_data={"url": "https://cdn.invalid/1.zip"})
    http.routes[("GET", "https://cdn.invalid/1.zip")] = FakeResponse(content=b"ZIP")
    assert fetch.download_file(NH_LINK, "two_step") == b"ZIP"
    assert http.calls[0][2] == {"Authorization": "secret"}
    assert "Authorization" not in http.calls[1][2]


def test_download_auth_overrides_per_download_auth(app, http):
    app.config["DOWNLOAD_AUTH"] = "global"
    http.routes[("POST", "https://api.invalid/x")] = FakeResponse(status_code=500)
    assert fetch.fetch_torrent("https://api.invalid/x", "own") is None
    assert http.calls[0][2] == {"Authorization": "global"}


# ---------------------------------------------------------------- library


class TestFinalize:
    def test_flattens_inner_dir_and_makes_icon(self, app, book_path):
        d = make_book_dir(book_path, "b1_dir", files=("2.jpg", "1.jpg"), inner="Torrent Name")
        book = add_book(uid="b1", completed=False)
        library.finalize(book)
        db.session.commit()
        assert listing(d) == ["1.jpg", "2.jpg", "icon.ico"]
        assert get_book().ready is True

    def test_flat_files_left_in_place(self, app, book_path):
        d = make_book_dir(book_path, "b1_dir", files=("1.jpg", "2.jpg"))
        library.finalize(add_book(uid="b1", completed=False))
        assert listing(d) == ["1.jpg", "2.jpg", "icon.ico"]

    def test_prefers_tmp_dir(self, app, book_path):
        d = make_book_dir(book_path, "b1_dir", files=("1.jpg",), inner="TMP_DIR")
        (d / "aaa_partial").mkdir()
        library.finalize(add_book(uid="b1", completed=False))
        assert (d / "1.jpg").exists() and not (d / "TMP_DIR").exists()


class TestPruneMissingBooks:
    def test_removes_only_missing_dirs(self, app, book_path):
        make_book_dir(book_path, "b1_dir")
        add_book(uid="b1")
        add_book(uid="gone")
        add_book(uid="pending", completed=False)
        assert library.prune_missing_books() == 1
        db.session.commit()
        assert sorted(b.uid for b in Book.query.all()) == ["b1", "pending"]

    @pytest.mark.parametrize("state", ["empty", "missing"])
    def test_skipped_when_library_not_mounted(self, app, book_path, state):
        if state == "missing":
            book_path.rmdir()
        add_book(uid="b1")
        add_book(uid="b2")
        assert library.prune_missing_books() == 0
        assert Book.query.count() == 2


# ---------------------------------------------------------------- scan_torrents


class TestScanTorrents:
    @pytest.mark.parametrize("state", ["uploading", "stalledUP", "pausedUP", "stoppedUP"])
    def test_finished_torrent_completes_book(self, app, book_path, qbt, state):
        make_book_dir(book_path, "b1_dir", inner="Name")
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state=state)
        scan()
        assert get_book().ready is True
        assert qbt.deleted == ["aaaa"]

    def test_downloading_torrent_left_alone(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state="downloading")
        scan()
        assert get_book().ready is False and not qbt.deleted

    def test_missing_torrent_removes_book(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        scan()
        assert get_book() is None

    def test_untracked_torrent_deleted(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state="downloading")
        qbt.add("FFFF", state="downloading")
        scan()
        assert qbt.deleted == ["ffff"]

    def test_errored_torrent_removes_book_in_same_scan(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state="error")
        scan()
        assert get_book() is None

    @pytest.mark.parametrize("setup", ["empty", "missing"])
    def test_finished_torrent_with_empty_or_missing_dir_does_not_crash_scan(self, app, book_path, qbt, setup):
        if setup == "empty":
            (book_path / "b1_dir").mkdir()
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        make_book_dir(book_path, "b2_dir", inner="Name")
        add_book(uid="b2", completed=False, torrent_hash="BBBB")
        qbt.add("AAAA", state="uploading")
        qbt.add("BBBB", state="uploading")
        scan()
        assert get_book("b1").ready is True
        assert get_book("b2").ready is True

    def test_finalize_error_does_not_abort_other_books(self, app, book_path, qbt, monkeypatch):
        make_book_dir(book_path, "b1_dir", inner="Name")
        make_book_dir(book_path, "b2_dir", inner="Name")
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        add_book(uid="b2", completed=False, torrent_hash="BBBB")
        qbt.add("AAAA", state="uploading")
        qbt.add("BBBB", state="uploading")
        real_finalize = library.finalize

        def flaky(book):
            if book.uid == "b1":
                raise OSError("disk hiccup")
            return real_finalize(book)

        monkeypatch.setattr(library, "finalize", flaky)
        scan()
        assert get_book("b1").ready is True
        assert (book_path / "b2_dir" / "icon.ico").exists()

    def test_stalled_torrent_force_downloaded(self, app, book_path, qbt, http):
        add_book(uid="b1", completed=False, torrent_hash="AAAA", source=NH_SOURCE)
        qbt.add("AAAA", state="stalledDL")
        http.routes[("POST", NH_LINK)] = FakeResponse(json_data={"url": "https://cdn.invalid/1.zip"})
        http.routes[("GET", "https://cdn.invalid/1.zip")] = FakeResponse(content=zip_bytes())
        scan(jobs.BREAK_THRESHOLD - 1)
        assert not http.calls
        scan()
        assert get_book().ready is True
        assert listing(book_path / "b1_dir") == ["1.jpg", "2.jpg", "icon.ico"]
        assert "aaaa" in qbt.deleted

    def test_stalled_without_force_source_goes_to_bottom_when_queue_waits(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA", source="https://example.com/x")
        add_book(uid="b2", completed=False, torrent_hash="BBBB")
        qbt.add("AAAA", state="stalledDL")
        qbt.add("BBBB", state="queuedDL")
        scan(jobs.BREAK_THRESHOLD)
        assert qbt.bottomed == ["AAAA"]
        assert not jobs.stalled_cnt


def test_run_cycle_rolls_back_on_error(app):
    def broken():
        db.session.add(Book(uid="x", title="t", dirname="d"))
        db.session.flush()
        raise RuntimeError("boom")

    assert jobs.run_cycle(broken) is False
    assert Book.query.count() == 0


# ---------------------------------------------------------------- scan_downloads


def route_torrent(http, uid="d1", torrent=None):
    http.routes[("POST", f"https://api.invalid/{uid}")] = FakeResponse(json_data={"url": f"https://cdn.invalid/{uid}"})
    http.routes[("GET", f"https://cdn.invalid/{uid}")] = FakeResponse(content=torrent or make_torrent(name="From API"))


class TestScanDownloads:
    def test_success_starts_torrent(self, app, book_path, qbt, http):
        add_download()
        route_torrent(http)
        scan_downloads()
        assert Book.query.filter_by(status=Status.QUEUED).count() == 0
        assert get_book("d1").title == "From API"
        assert http.calls[0][2] == {"Authorization": "tok"}

    def test_failure_backs_off_and_blocks_queue(self, app, book_path, qbt, http):
        add_download("d1", "https://api.invalid/d1")
        add_download("d2", "https://api.invalid/d2")
        http.routes[("POST", "https://api.invalid/d1")] = FakeResponse(status_code=500)
        route_torrent(http, "d2")
        scan_downloads()
        assert [c[1] for c in http.calls] == ["https://api.invalid/d1"]
        assert get_book("d1").retry_at > time.time()

    def test_waiting_download_blocks_queue(self, app, book_path, qbt, http):
        add_download("d1", "https://api.invalid/d1", wait=int(time.time()) + 100)
        add_download("d2", "https://api.invalid/d2")
        route_torrent(http, "d2")
        scan_downloads()
        assert not http.calls

    @pytest.mark.parametrize("response", [
        FakeResponse(content=b"<html>"),
        FakeResponse(json_data={"no_url": 1}),
    ])
    def test_bad_info_response_backs_off(self, app, book_path, qbt, http, response):
        add_download()
        http.routes[("POST", "https://api.invalid/d1")] = response
        scan_downloads()
        assert get_book("d1").retry_at > time.time()

    def test_invalid_torrent_backs_off_and_keeps_old_book(self, app, book_path, qbt, http):
        old_dir = make_book_dir(book_path, "d1_old")
        add_book(uid="d1", dirname="d1_old")
        add_download()
        route_torrent(http, torrent=b"not a torrent")
        scan_downloads()
        assert get_book("d1").retry_at > time.time()
        assert old_dir.exists() and get_book("d1").ready is True

    def test_success_replaces_old_book(self, app, book_path, qbt, http):
        old_dir = make_book_dir(book_path, "d1_old")
        add_book(uid="d1", dirname="d1_old")
        add_download()
        route_torrent(http)
        scan_downloads()
        assert not old_dir.exists()
        book = get_book("d1")
        assert (book.ready, book.status) == (False, Status.DOWNLOADING)
        assert book.dirname.startswith("d1_") and book.dirname != "d1_old"

    def test_failure_after_add_removes_new_torrent_and_files(self, app, book_path, qbt, http, monkeypatch):
        # The old copy cannot be removed (e.g. owned by another uid): the retry must not leave the torrent
        # it just added, or the files that torrent downloaded, behind on every attempt.
        old_dir = make_book_dir(book_path, "d1_old")
        add_book(uid="d1", dirname="d1_old")
        add_download()
        route_torrent(http)
        monkeypatch.setattr(downloads, "new_dirname", lambda uid: f"{uid}_new")

        def remove_files(book):
            (book_path / "d1_new").mkdir()  # qBittorrent already started writing here
            raise PermissionError(13, "Permission denied", str(book_path / book.dirname))

        monkeypatch.setattr(library, "remove_files", remove_files)
        for _ in range(2):
            Book.query.filter_by(uid="d1").first().retry_at = None
            scan_downloads()
            assert not qbt.torrents
            assert not (book_path / "d1_new").exists()
        assert len(qbt.deleted) == 2
        book = get_book("d1")
        assert (book.ready, book.dirname, book.status) == (True, "d1_old", Status.QUEUED)
        assert book.retry_at > time.time()
        assert old_dir.exists()


# ---------------------------------------------------------------- upload edge cases / startup helpers


def upload(client, data):
    return client.post("/api/book", content_type="multipart/form-data", data={"admin_key": ADMIN_KEY, **data})


def test_failed_reupload_keeps_old_book(client, qbt, book_path):
    old_dir = make_book_dir(book_path, "b1_old")
    add_book(uid="b1", dirname="b1_old")
    qbt.add_result = "Fails."
    res = upload(client, {"uid": "b1", "file": (io.BytesIO(make_torrent()), "x.torrent")})
    assert res.status_code == 502
    assert old_dir.exists()
    assert get_book("b1").ready is True


def test_upload_accepts_qbittorrent_52_json_reply(client, qbt, book_path):
    # qBittorrent 5.2+ (Web API 2.14) answers torrents/add with JSON counts instead of "Ok.".
    old_dir = make_book_dir(book_path, "b1_old")
    add_book(uid="b1", dirname="b1_old")
    qbt.add_result = TorrentsAddedMetadata(
        {"success_count": 1, "pending_count": 0, "failure_count": 0, "added_torrent_ids": ["x"]})
    res = upload(client, {"uid": "b1", "file": (io.BytesIO(make_torrent()), "x.torrent")})
    assert res.status_code == 200
    assert not old_dir.exists()
    book = get_book("b1")
    assert (book.ready, book.status) == (False, Status.DOWNLOADING)
    assert book.torrent_hash.lower() in qbt.torrents


def test_upload_accepts_qbittorrent_52_pending_reply(client, qbt):
    qbt.add_result = TorrentsAddedMetadata({"success_count": 0, "pending_count": 1, "failure_count": 0})
    res = upload(client, {"uid": "b1", "file": (io.BytesIO(make_torrent()), "x.torrent")})
    assert res.status_code == 200
    assert get_book("b1").status == Status.DOWNLOADING


@pytest.mark.parametrize("reply", [
    TorrentsAddedMetadata({"success_count": 0, "pending_count": 0, "failure_count": 1}),
    Conflict409Error("nothing added"),
])
def test_failed_reupload_keeps_old_book_qbittorrent_52(client, qbt, book_path, reply):
    old_dir = make_book_dir(book_path, "b1_old")
    add_book(uid="b1", dirname="b1_old")
    qbt.add_result = reply
    res = upload(client, {"uid": "b1", "file": (io.BytesIO(make_torrent()), "x.torrent")})
    assert res.status_code == 502
    assert old_dir.exists()
    assert get_book("b1").ready is True


def test_invalid_torrent_upload_400(client, qbt, book_path):
    res = upload(client, {"uid": "b1", "file": (io.BytesIO(b"garbage"), "x.torrent")})
    assert res.status_code == 400
    assert not qbt.torrents and get_book("b1") is None


def test_seed_archive(client, qbt, app, tmp_path):
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    app.config["SEED_PATH"] = seeds
    torrent = make_torrent()
    assert upload(client, {"uid": "b1", "file": (io.BytesIO(torrent), "x.torrent")}).status_code == 200
    assert (seeds / "b1.torrent").read_bytes() == torrent


def test_clean_uncompleted(app, book_path, qbt):
    make_book_dir(book_path, "done_dir", inner="Name")
    add_book(uid="done", completed=False, torrent_hash="AAAA")
    stale_dir = make_book_dir(book_path, "stale_dir")
    add_book(uid="stale", completed=False, torrent_hash="BBBB")
    qbt.add("AAAA", state="uploading")
    qbt.add("BBBB", state="downloading")
    qbt.add("CCCC", state="downloading")
    assert jobs.run_cycle(jobs.clean_uncompleted)
    assert get_book("done").ready is True
    assert get_book("stale") is None and not stale_dir.exists()
    assert not qbt.torrents


def test_dispose_pool_gives_fresh_pool(app):
    db.session.execute(db.text("SELECT 1"))
    before = db.engine.pool
    models.dispose_pool(app)
    assert db.engine.pool is not before
    db.session.execute(db.text("SELECT 1"))
