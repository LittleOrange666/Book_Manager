import sqlalchemy as sa

from .extensions import db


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


def dispose_pool(app):
    """For gunicorn's post_fork: drop DB connections inherited from the master so each worker opens
    its own. close=False leaves the master's sockets untouched."""
    with app.app_context():
        db.engine.dispose(close=False)
