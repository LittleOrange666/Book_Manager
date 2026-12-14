import pytest

from conftest import ADMIN_KEY
from modules import api, constants, datas, login


def stored_password(username):
    return datas.User.query.filter_by(username=username).first().password


def test_signup_stores_hash_and_logs_in(client):
    res = client.post("/api/signup", data={"username": "alice", "password": "pw"})
    assert res.status_code == 200
    assert stored_password("alice").startswith("scrypt:")
    assert client.get("/api/downloads/status").status_code == 200


def test_signup_duplicate_username_fails(client):
    client.post("/api/signup", data={"username": "alice", "password": "pw"})
    res = client.post("/api/signup", data={"username": "alice", "password": "other"})
    assert res.status_code == 401


def test_signup_refused_behind_proxy(client):
    res = client.post("/api/signup", data={"username": "alice", "password": "pw"},
                      headers={"X-Forwarded-For": "1.2.3.4"})
    assert res.status_code == 403
    assert client.get("/signup", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403


def test_login_wrong_password(client):
    login.create_user("alice", "pw")
    assert client.post("/api/login", data={"username": "alice", "password": "nope"}).status_code == 403
    assert client.post("/api/login", data={"username": "ghost", "password": "pw"}).status_code == 403


def test_legacy_plaintext_password_is_rehashed_on_login(app):
    datas.db.session.add(datas.User(username="old", password="plain-pw"))
    datas.db.session.commit()
    c = app.test_client()
    assert c.post("/api/login", data={"username": "old", "password": "wrong"}).status_code == 403
    assert stored_password("old") == "plain-pw"
    assert c.post("/api/login", data={"username": "old", "password": "plain-pw"}).status_code == 200
    assert stored_password("old").startswith("scrypt:")
    assert app.test_client().post("/api/login", data={"username": "old", "password": "plain-pw"}).status_code == 200


def test_logout(user_client):
    assert user_client.post("/api/logout").status_code == 200
    assert user_client.get("/api/downloads/status").status_code == 401


@pytest.mark.parametrize("url", ["/api/index", "/api/downloads/status", "/api/book?uid=x"])
def test_read_api_requires_login(client, url):
    assert client.get(url).status_code == 401


@pytest.mark.parametrize("url", ["/books/x", "/image/d/1.jpg", "/icon/d"])
def test_pages_redirect_to_login(client, url):
    res = client.get(url)
    assert res.status_code == 302
    assert res.headers["Location"].startswith("/login")


class TestCheckAdmin:
    def test_correct_key(self, app):
        with app.test_request_context():
            assert api.check_admin({"admin_key": ADMIN_KEY})

    def test_wrong_or_missing_key(self, app):
        with app.test_request_context():
            assert not api.check_admin({"admin_key": "bad"})
            assert not api.check_admin({"admin_key": None})
            assert not api.check_admin({})

    def test_empty_admin_key_disables_key_access(self, app, monkeypatch):
        monkeypatch.setattr(constants, "admin_key", "")
        with app.test_request_context():
            assert not api.check_admin({"admin_key": ""})
            assert not api.check_admin({})

    def test_admin_user_needs_no_key(self, admin_client, book_path):
        assert admin_client.delete("/api/book", data={"uid": "missing"}).status_code == 404

    def test_normal_user_without_key_is_refused(self, user_client, book_path):
        assert user_client.delete("/api/book", data={"uid": "missing"}).status_code == 403
