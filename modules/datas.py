import os
from contextlib import contextmanager

import sqlalchemy as sa
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import sessionmaker

from . import server, constants

app = server.app
datafile = constants.data_path / "data.sqlite"
sqlite_url = 'sqlite:///' + str(datafile)
if all(k in os.environ for k in ("MYSQL_DB", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_HOST")):
    DB = os.environ["MYSQL_DB"]
    USER = os.environ["MYSQL_USER"]
    PASSWORD = os.environ["MYSQL_PASSWORD"]
    HOST = os.environ["MYSQL_HOST"]
    mysql_url = f"mysql+pymysql://{USER}:{PASSWORD}@{HOST}/{DB}"
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SQLALCHEMY_DATABASE_URI'] = mysql_url
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        "pool_pre_ping": True
    }
elif all(k in os.environ for k in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST")):
    DB = os.environ["POSTGRES_DB"]
    USER = os.environ["POSTGRES_USER"]
    PASSWORD = os.environ["POSTGRES_PASSWORD"]
    HOST = os.environ["POSTGRES_HOST"]
    postgres_url = f"postgresql+psycopg2://{USER}:{PASSWORD}@{HOST}/{DB}"
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SQLALCHEMY_DATABASE_URI'] = postgres_url
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        "pool_pre_ping": True
    }
else:
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = True
    app.config['SQLALCHEMY_DATABASE_URI'] = sqlite_url

db = SQLAlchemy(app)


class Book(db.Model):
    __tablename__ = 'books'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    uid = db.Column(db.String(100), unique=True, nullable=False)
    title = db.Column(db.String(500), nullable=False)
    dirname = db.Column(db.String(200), nullable=False)
    completed = db.Column(db.Boolean, default=True)
    source = db.Column(db.String(100), nullable=True)
    torrent_hash = db.Column(db.String(40), nullable=True)


class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    info = db.Column(db.JSON, nullable=True)


class Download(db.Model):
    __tablename__ = 'downloads'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    uid = db.Column(db.String(100), unique=True, nullable=False)
    title = db.Column(db.String(500), nullable=False)
    dirname = db.Column(db.String(200), nullable=False)
    source = db.Column(db.String(100), nullable=True)
    auth = db.Column(db.String(200), nullable=False)
    link = db.Column(db.String(200), nullable=False)
    wait = db.Column(db.Integer, nullable=False)


def ensure_schema():
    """Patch columns on databases created before a model change (create_all never alters tables)."""
    inspector = sa.inspect(db.engine)
    if "users" not in inspector.get_table_names():
        return
    pw = next(c for c in inspector.get_columns("users") if c["name"] == "password")
    length = getattr(pw["type"], "length", None)
    if length is None or length >= 255:
        return
    dialect = db.engine.dialect.name
    if dialect == "mysql":
        stmt = "ALTER TABLE users MODIFY password VARCHAR(255) NOT NULL"
    elif dialect == "postgresql":
        stmt = "ALTER TABLE users ALTER COLUMN password TYPE VARCHAR(255)"
    else:
        return  # SQLite does not enforce VARCHAR length
    with db.engine.begin() as conn:
        conn.execute(sa.text(stmt))


def reset_pool_after_fork(server=None, worker=None):
    """gunicorn post_fork hook: drop connections inherited from the master (which used the DB at
    startup and runs the background worker) so each worker opens its own. close=False leaves the
    master's sockets untouched."""
    with app.app_context():
        db.engine.dispose(close=False)


@contextmanager
def SessionContext():
    session = sessionmaker(bind=db.engine)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
