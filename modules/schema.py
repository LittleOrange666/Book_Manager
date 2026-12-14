"""Bring the database schema up to date (Alembic via Flask-Migrate; scripts in migrations/)."""
import flask_migrate
import sqlalchemy as sa
from loguru import logger

from .extensions import db

BASELINE = "0001_baseline"


def is_current() -> bool:
    """True when the database is at the newest migration (the worker waits for the web service to migrate)."""
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from flask import current_app

    head = ScriptDirectory(current_app.extensions["migrate"].directory).get_current_head()
    with db.engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision() == head


def upgrade_database():
    """Run pending migrations. Call inside an app context.

    A database created by db.create_all() before migrations existed has tables but no
    alembic_version; it is stamped as the baseline first so its tables are not created twice.
    """
    tables = set(sa.inspect(db.engine).get_table_names())
    if "alembic_version" not in tables and "books" in tables:
        logger.info(f"Existing database without migration history: stamping {BASELINE}")
        flask_migrate.stamp(revision=BASELINE)
    flask_migrate.upgrade()
