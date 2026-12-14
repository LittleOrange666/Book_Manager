import flask_migrate
import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory

from modules import create_app, schema
from modules.extensions import db
from modules.models import Book, Status, User


@pytest.fixture
def bare_app(config):
    """An app whose database is empty (no create_all)."""
    app = create_app(config)
    with app.app_context():
        yield app
        db.session.remove()
        db.engine.dispose()


def head_revision(app):
    return ScriptDirectory(app.extensions["migrate"].directory).get_current_head()


def current_revision():
    with db.engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def schema_diff():
    with db.engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        return compare_metadata(ctx, db.metadata)


def test_migrations_build_the_model_schema(bare_app):
    schema.upgrade_database()
    assert current_revision() == head_revision(bare_app)
    assert schema_diff() == []


def test_is_current(bare_app):
    assert schema.is_current() is False
    schema.upgrade_database()
    assert schema.is_current() is True


def test_upgrade_is_idempotent(bare_app):
    schema.upgrade_database()
    schema.upgrade_database()
    assert current_revision() == head_revision(bare_app)


def test_legacy_create_all_database_is_stamped_and_upgraded(bare_app):
    # What db.create_all() built before migrations existed (password VARCHAR(100), no alembic_version).
    with db.engine.begin() as conn:
        conn.execute(sa.text(
            "CREATE TABLE books (id INTEGER PRIMARY KEY, uid VARCHAR(100) NOT NULL UNIQUE, title VARCHAR(500) NOT NULL,"
            " dirname VARCHAR(200) NOT NULL, completed BOOLEAN, source VARCHAR(100), torrent_hash VARCHAR(40))"))
        conn.execute(sa.text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(100) NOT NULL UNIQUE,"
            " password VARCHAR(100) NOT NULL, is_admin BOOLEAN, info JSON)"))
        conn.execute(sa.text(
            "CREATE TABLE downloads (id INTEGER PRIMARY KEY, uid VARCHAR(100) NOT NULL UNIQUE,"
            " title VARCHAR(500) NOT NULL, dirname VARCHAR(200) NOT NULL, source VARCHAR(100),"
            " auth VARCHAR(200) NOT NULL, link VARCHAR(200) NOT NULL, wait INTEGER NOT NULL)"))
        conn.execute(sa.text("INSERT INTO users (username, password) VALUES ('old', 'plain')"))
        conn.execute(sa.text(
            "INSERT INTO books (uid, title, dirname, completed, torrent_hash) VALUES"
            " ('done', 'Done', 'done_dir', 1, 'H1'),"
            " ('dl', 'Downloading', 'dl_dir', 0, 'H2'),"
            " ('requeued', 'Old title', 'rq_dir', 1, 'H3'),"
            " ('dlq', 'DL and queued', 'dlq_dir', 0, 'H4')"))
        conn.execute(sa.text(
            "INSERT INTO downloads (uid, title, dirname, source, auth, link, wait) VALUES"
            " ('requeued', 'New title', 'x', 'src', 'a1', 'l1', 100),"
            " ('fresh', '', 'y', NULL, 'a2', 'l2', 200),"
            " ('dlq', '', 'z', NULL, 'a3', 'l3', 300)"))
    schema.upgrade_database()
    assert current_revision() == head_revision(bare_app)
    password = next(c for c in sa.inspect(db.engine).get_columns("users") if c["name"] == "password")
    assert password["type"].length == 255
    assert User.query.filter_by(username="old").one().password == "plain"

    def row(uid):
        b = Book.query.filter_by(uid=uid).one()
        return b.ready, b.status, b.dirname, b.torrent_hash, b.link, b.retry_at

    assert row("done") == (True, Status.COMPLETED, "done_dir", "H1", None, None)
    assert row("dl") == (False, Status.DOWNLOADING, "dl_dir", "H2", None, None)
    assert row("requeued") == (True, Status.QUEUED, "rq_dir", "H3", "l1", 100)
    assert Book.query.filter_by(uid="requeued").one().title == "New title"
    assert row("fresh") == (False, Status.QUEUED, None, None, "l2", 200)
    assert row("dlq") == (False, Status.QUEUED, None, None, "l3", 300)
    queue = Book.query.filter_by(status=Status.QUEUED).order_by(Book.queued_at).all()
    assert [b.uid for b in queue] == ["requeued", "fresh", "dlq"]
    assert "downloads" not in sa.inspect(db.engine).get_table_names()


def test_status_migration_downgrade_restores_downloads(bare_app):
    schema.upgrade_database()
    db.session.add_all([
        Book(uid="ready", title="R", dirname="r_dir", ready=True, status=Status.COMPLETED),
        Book(uid="queued", title="Q", ready=False, status=Status.QUEUED, link="l", auth="a", retry_at=5),
    ])
    db.session.commit()
    db.session.remove()
    flask_migrate.downgrade(revision="0002_password_hash_length")
    with db.engine.connect() as conn:
        books = conn.execute(sa.text("SELECT uid, completed FROM books")).all()
        downloads = conn.execute(sa.text("SELECT uid, link, wait FROM downloads")).all()
    assert [(uid, bool(completed)) for uid, completed in books] == [("ready", True)]
    assert downloads == [("queued", "l", 5)]
    flask_migrate.upgrade()
    assert current_revision() == head_revision(bare_app)
