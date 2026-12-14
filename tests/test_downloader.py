import io
import time
import zipfile

import pytest

from conftest import FakeResponse, add_book, jpeg_bytes, make_book_dir, make_torrent
from modules import datas, downloader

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
        downloader.scan_torrents(datas.db.session)
        datas.db.session.commit()


def book(uid="b1"):
    return datas.Book.query.filter_by(uid=uid).first()


# ---------------------------------------------------------------- torrent helpers


def test_torrent_hash_and_title():
    t = make_torrent(name="My Title")
    h = downloader.calculate_torrent_hash(t)
    assert len(h) == 40 and h == h.upper()
    assert downloader.extract_torrent_title(t) == "My Title"
    with pytest.raises(Exception):
        downloader.calculate_torrent_hash(b"not a torrent")


def test_force_download_info():
    assert downloader.force_download_info(NH_SOURCE) == (NH_LINK, "two_step", "zip")
    assert downloader.force_download_info("https://example.com/x") is None


# ---------------------------------------------------------------- resolve


class TestResolve:
    def test_flattens_inner_dir_and_makes_icon(self, app, book_path):
        d = make_book_dir(book_path, "b1_dir", files=("2.jpg", "1.jpg"), inner="Torrent Name")
        add_book(uid="b1", completed=False)
        downloader.resolve(datas.db.session, "b1")
        datas.db.session.commit()
        assert sorted(p.name for p in d.iterdir()) == ["1.jpg", "2.jpg", "icon.ico"]
        assert book().completed is True

    def test_flat_files_left_in_place(self, app, book_path):
        d = make_book_dir(book_path, "b1_dir", files=("1.jpg", "2.jpg"))
        add_book(uid="b1", completed=False)
        downloader.resolve(datas.db.session, "b1")
        assert sorted(p.name for p in d.iterdir()) == ["1.jpg", "2.jpg", "icon.ico"]

    def test_prefers_tmp_dir(self, app, book_path):
        d = make_book_dir(book_path, "b1_dir", files=("1.jpg",), inner="TMP_DIR")
        (d / "aaa_partial").mkdir()
        add_book(uid="b1", completed=False)
        downloader.resolve(datas.db.session, "b1")
        assert (d / "1.jpg").exists() and not (d / "TMP_DIR").exists()


# ---------------------------------------------------------------- scan_torrents


class TestScanTorrents:
    def test_finished_torrent_completes_book(self, app, book_path, qbt):
        make_book_dir(book_path, "b1_dir", inner="Name")
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state="uploading")
        scan()
        assert book().completed is True
        assert qbt.deleted == ["aaaa"]

    def test_downloading_torrent_left_alone(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state="downloading")
        scan()
        assert book().completed is False and not qbt.deleted

    def test_missing_torrent_removes_book(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        scan()
        assert book() is None

    def test_untracked_torrent_deleted(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state="downloading")
        qbt.add("FFFF", state="downloading")
        scan()
        assert qbt.deleted == ["ffff"]

    def test_stalled_torrent_force_downloaded(self, app, book_path, qbt, http):
        add_book(uid="b1", completed=False, torrent_hash="AAAA", source=NH_SOURCE)
        qbt.add("AAAA", state="stalledDL")
        http.routes[("POST", NH_LINK)] = FakeResponse(json_data={"url": "https://cdn.invalid/1.zip"})
        http.routes[("GET", "https://cdn.invalid/1.zip")] = FakeResponse(content=zip_bytes())
        scan(downloader.BREAK_THRESHOLD - 1)
        assert not http.calls
        scan()
        assert book().completed is True
        assert sorted(p.name for p in (book_path / "b1_dir").iterdir()) == ["1.jpg", "2.jpg", "icon.ico"]
        assert "aaaa" in qbt.deleted

    def test_stalled_without_force_source_goes_to_bottom_when_queue_waits(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA", source="https://example.com/x")
        add_book(uid="b2", completed=False, torrent_hash="BBBB")
        qbt.add("AAAA", state="stalledDL")
        qbt.add("BBBB", state="queuedDL")
        scan(downloader.BREAK_THRESHOLD)
        assert qbt.bottomed == ["AAAA"]
        assert not downloader.stalled_cnt

    @pytest.mark.parametrize("state", ["pausedUP", "stoppedUP"])
    def test_stopped_finished_torrent_completes_book(self, app, book_path, qbt, state):
        make_book_dir(book_path, "b1_dir", inner="Name")
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state=state)
        scan()
        assert book().completed is True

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
        assert book("b1").completed is True
        assert book("b2").completed is True

    def test_resolve_error_does_not_abort_other_books(self, app, book_path, qbt, monkeypatch):
        make_book_dir(book_path, "b1_dir", inner="Name")
        make_book_dir(book_path, "b2_dir", inner="Name")
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        add_book(uid="b2", completed=False, torrent_hash="BBBB")
        qbt.add("AAAA", state="uploading")
        qbt.add("BBBB", state="uploading")
        real_resolve = downloader.resolve

        def flaky(dbsession, uid):
            if uid == "b1":
                raise OSError("disk hiccup")
            return real_resolve(dbsession, uid)

        monkeypatch.setattr(downloader, "resolve", flaky)
        scan()
        assert book("b1").completed is True
        assert (book_path / "b2_dir" / "icon.ico").exists()

    def test_errored_torrent_removes_book_in_same_scan(self, app, book_path, qbt):
        add_book(uid="b1", completed=False, torrent_hash="AAAA")
        qbt.add("AAAA", state="error")
        scan()
        assert book() is None


# ---------------------------------------------------------------- scan_downloads / download_file


def add_download(uid="d1", link="https://api.invalid/d1", wait=0):
    datas.db.session.add(datas.Download(uid=uid, title="", dirname=f"{uid}_dir", source="", auth="tok",
                                        link=link, wait=wait))
    datas.db.session.commit()


class TestScanDownloads:
    def test_success_starts_torrent(self, app, book_path, qbt, http):
        add_download()
        http.routes[("POST", "https://api.invalid/d1")] = FakeResponse(json_data={"url": "https://cdn.invalid/t"})
        http.routes[("GET", "https://cdn.invalid/t")] = FakeResponse(content=make_torrent(name="From API"))
        downloader.scan_downloads(datas.db.session)
        datas.db.session.commit()
        assert datas.Download.query.count() == 0
        assert book("d1").title == "From API"
        assert http.calls[0][2] == {"Authorization": "tok"}

    def test_failure_backs_off_and_blocks_queue(self, app, book_path, qbt, http):
        add_download("d1", "https://api.invalid/d1")
        add_download("d2", "https://api.invalid/d2")
        http.routes[("POST", "https://api.invalid/d1")] = FakeResponse(status_code=500)
        downloader.scan_downloads(datas.db.session)
        datas.db.session.commit()
        assert [c[1] for c in http.calls] == ["https://api.invalid/d1"]
        assert datas.Download.query.filter_by(uid="d1").one().wait > time.time()

    @pytest.mark.parametrize("response", [
        FakeResponse(content=b"<html>"),
        FakeResponse(json_data={"no_url": 1}),
    ])
    def test_bad_info_response_backs_off(self, app, book_path, qbt, http, response):
        add_download()
        http.routes[("POST", "https://api.invalid/d1")] = response
        downloader.scan_downloads(datas.db.session)
        assert datas.Download.query.one().wait > time.time()

    def test_invalid_torrent_backs_off_and_keeps_old_book(self, app, book_path, qbt, http):
        old_dir = make_book_dir(book_path, "d1_old")
        add_book(uid="d1", dirname="d1_old")
        add_download()
        http.routes[("POST", "https://api.invalid/d1")] = FakeResponse(json_data={"url": "https://cdn.invalid/t"})
        http.routes[("GET", "https://cdn.invalid/t")] = FakeResponse(content=b"not a torrent")
        downloader.scan_downloads(datas.db.session)
        datas.db.session.commit()
        assert datas.Download.query.one().wait > time.time()
        assert old_dir.exists() and book("d1").completed is True

    def test_success_replaces_old_book(self, app, book_path, qbt, http):
        old_dir = make_book_dir(book_path, "d1_old")
        add_book(uid="d1", dirname="d1_old")
        add_download()
        http.routes[("POST", "https://api.invalid/d1")] = FakeResponse(json_data={"url": "https://cdn.invalid/t"})
        http.routes[("GET", "https://cdn.invalid/t")] = FakeResponse(content=make_torrent())
        downloader.scan_downloads(datas.db.session)
        datas.db.session.commit()
        assert not old_dir.exists()
        assert book("d1").completed is False and book("d1").dirname == "d1_dir"


def test_two_step_download_keeps_auth_on_first_request_only(monkeypatch, http):
    monkeypatch.setenv("DOWNLOAD_AUTH", "secret")
    http.routes[("POST", NH_LINK)] = FakeResponse(json_data={"url": "https://cdn.invalid/1.zip"})
    http.routes[("GET", "https://cdn.invalid/1.zip")] = FakeResponse(content=b"ZIP")
    assert downloader.download_file(NH_LINK, "two_step") == b"ZIP"
    assert http.calls[0][2] == {"Authorization": "secret"}
    assert "Authorization" not in http.calls[1][2]


def test_failed_reupload_keeps_old_book(client, qbt, book_path):
    from conftest import ADMIN_KEY
    old_dir = make_book_dir(book_path, "b1_old")
    add_book(uid="b1", dirname="b1_old")
    qbt.add_result = "Fails."
    res = client.post("/api/book", content_type="multipart/form-data", data={
        "uid": "b1", "admin_key": ADMIN_KEY, "file": (io.BytesIO(make_torrent()), "x.torrent")})
    assert res.status_code == 502
    assert old_dir.exists()
    assert book("b1").completed is True


def test_invalid_torrent_upload_400(client, qbt, book_path):
    from conftest import ADMIN_KEY
    res = client.post("/api/book", content_type="multipart/form-data", data={
        "uid": "b1", "admin_key": ADMIN_KEY, "file": (io.BytesIO(b"garbage"), "x.torrent")})
    assert res.status_code == 400
    assert not qbt.torrents and book("b1") is None


# ---------------------------------------------------------------- startup prune / fork hook


class TestPruneMissingBooks:
    def test_removes_only_missing_dirs(self, app, book_path):
        make_book_dir(book_path, "b1_dir")
        add_book(uid="b1")
        add_book(uid="gone")
        add_book(uid="pending", completed=False)
        assert downloader.prune_missing_books(datas.db.session) == 1
        datas.db.session.commit()
        assert sorted(b.uid for b in datas.Book.query.all()) == ["b1", "pending"]

    @pytest.mark.parametrize("state", ["empty", "missing"])
    def test_skipped_when_library_not_mounted(self, app, book_path, state):
        if state == "missing":
            book_path.rmdir()
        add_book(uid="b1")
        add_book(uid="b2")
        assert downloader.prune_missing_books(datas.db.session) == 0
        assert datas.Book.query.count() == 2


def test_reset_pool_after_fork_gives_fresh_pool(app):
    datas.db.session.execute(datas.sa.text("SELECT 1"))
    before = datas.db.engine.pool
    datas.reset_pool_after_fork(None, None)
    assert datas.db.engine.pool is not before
    datas.db.session.execute(datas.sa.text("SELECT 1"))
