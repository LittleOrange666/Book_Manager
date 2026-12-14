import pytest

from conftest import make_book_dir


@pytest.fixture
def library(book_path):
    make_book_dir(book_path, "b1_dir", files=("1.jpg",))
    (book_path / "b1_dir" / "icon.ico").write_bytes(b"ICO")
    (book_path.parent / "secret.txt").write_text("SECRET")
    return book_path


def test_image_served(user_client, library):
    res = user_client.get("/image/b1_dir/1.jpg")
    assert res.status_code == 200
    assert res.data == (library / "b1_dir" / "1.jpg").read_bytes()


def test_icon_served(user_client, library):
    res = user_client.get("/icon/b1_dir")
    assert res.status_code == 200
    assert res.mimetype == "image/x-icon"


def test_missing_files_404(user_client, library):
    assert user_client.get("/image/b1_dir/9.jpg").status_code == 404
    assert user_client.get("/icon/nope").status_code == 404


@pytest.mark.parametrize("url", [
    "/image/../secret.txt",
    "/image/%2e%2e/secret.txt",
    "/image/b1_dir/..",
    "/icon/..",
])
def test_path_traversal_blocked(user_client, library, url):
    res = user_client.get(url)
    assert res.status_code == 404
    assert b"SECRET" not in res.data


def test_api_docs(client):
    res = client.get("/api-docs")
    assert res.status_code == 301 and res.headers["Location"] == "/api/docs"
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/swagger.json").status_code == 200


def test_public_pages(client):
    assert client.get("/").status_code == 200
    assert client.get("/login").status_code == 200
    assert client.get("/signup").status_code == 200
    res = client.get("/sw.js")
    assert res.status_code == 200
    assert "no-cache" in res.headers["Cache-Control"]
