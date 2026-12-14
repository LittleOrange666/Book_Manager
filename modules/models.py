from .extensions import db

# Schema changes need a migration: `flask --app modules:create_app db revision --autogenerate -m "..."`
# (see CLAUDE.md), then review the generated script in migrations/versions/.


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


def dispose_pool(app):
    """For gunicorn's post_fork: drop DB connections inherited from the master so each worker opens
    its own. close=False leaves the master's sockets untouched."""
    with app.app_context():
        db.engine.dispose(close=False)
