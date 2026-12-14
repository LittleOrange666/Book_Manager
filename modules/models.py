from .extensions import db

# Schema changes need a migration: `flask --app modules:create_app db revision --autogenerate -m "..."`
# (see CLAUDE.md), then review the generated script in migrations/versions/.


class Status:
    """Book.status: where the book's download job is. Independent of Book.ready."""
    QUEUED = "queued"            # waiting for the worker to fetch the torrent from `link`
    DOWNLOADING = "downloading"  # torrent `torrent_hash` is in qBittorrent
    COMPLETED = "completed"      # no job pending


class Book(db.Model):
    """One row per uid. `ready` means readable files exist in `dirname`; `status` tracks the download job.

    A ready book can be queued for re-download (status QUEUED) and stays readable until the new
    torrent is accepted; then its old files are removed and it becomes not ready / DOWNLOADING.
    """
    __tablename__ = 'books'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    uid = db.Column(db.String(100), unique=True, nullable=False)
    title = db.Column(db.String(500), nullable=False)
    dirname = db.Column(db.String(200), nullable=True)  # None while queued with no copy on disk yet
    ready = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(20), nullable=False, default=Status.COMPLETED)
    source = db.Column(db.String(100), nullable=True)
    torrent_hash = db.Column(db.String(40), nullable=True)  # uppercase; set while DOWNLOADING
    # Queued download job (status QUEUED): POST `link` with `auth` to get the torrent URL.
    link = db.Column(db.String(200), nullable=True)
    auth = db.Column(db.String(200), nullable=True)
    queued_at = db.Column(db.Integer, nullable=True)  # queue order (epoch seconds)
    retry_at = db.Column(db.Integer, nullable=True)   # do not try before this (epoch seconds)

    def clear_job(self):
        self.link = self.auth = self.queued_at = self.retry_at = None


class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    info = db.Column(db.JSON, nullable=True)


def dispose_pool(app):
    """For gunicorn's post_fork: drop DB connections inherited from the master so each worker opens
    its own. close=False leaves the master's sockets untouched."""
    with app.app_context():
        db.engine.dispose(close=False)
