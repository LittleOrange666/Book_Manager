import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory

from modules import create_app, schema
from modules.extensions import db
from modules.models import User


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
            "INSERT INTO books (uid, title, dirname, completed) VALUES ('b1', 'T', 'b1_dir', 1)"))
    schema.upgrade_database()
    assert current_revision() == head_revision(bare_app)
    password = next(c for c in sa.inspect(db.engine).get_columns("users") if c["name"] == "password")
    assert password["type"].length == 255
    assert User.query.filter_by(username="old").one().password == "plain"
