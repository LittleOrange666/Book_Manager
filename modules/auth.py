import hmac
from functools import wraps

from flask import current_app
from flask_login import UserMixin, current_user
from flask_restx import abort
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db, login_manager
from .models import User as UserRecord

_HASH_PREFIXES = ("scrypt:", "pbkdf2:")


class User(UserMixin):
    """flask-login user; the session id is the username."""

    def __init__(self, record: UserRecord):
        self.inner_id = record.id
        self.id = record.username
        self.username = record.username
        self.is_admin = record.is_admin
        self.info = record.info


def init_app(app):
    login_manager.init_app(app)
    login_manager.session_protection = "basic"
    login_manager.login_view = "pages.login_page"


@login_manager.user_loader
def load_user(username):
    record = UserRecord.query.filter_by(username=username).first()
    return User(record) if record else None


def _check_password(stored: str, password: str) -> bool:
    if stored.startswith(_HASH_PREFIXES):
        return check_password_hash(stored, password)
    # Legacy plain-text password from before hashing was introduced.
    return hmac.compare_digest(stored.encode(), password.encode())


def try_login(username, password) -> User | None:
    record = UserRecord.query.filter_by(username=username).first()
    if not record or not _check_password(record.password, password):
        return None
    if not record.password.startswith(_HASH_PREFIXES):
        record.password = generate_password_hash(password)
        db.session.commit()
    return User(record)


def create_user(username, password, is_admin=False, info="") -> User | None:
    if UserRecord.query.filter_by(username=username).first():
        return None
    record = UserRecord(username=username, password=generate_password_hash(password), is_admin=is_admin, info=info)
    db.session.add(record)
    db.session.commit()
    return User(record)


def is_admin_request(admin_key: str | None) -> bool:
    """Logged-in admins always pass; otherwise the request must carry ADMIN_KEY (disabled when unset)."""
    if current_user.is_authenticated and current_user.is_admin:
        return True
    expected = current_app.config["ADMIN_KEY"]
    if not expected:
        return False
    return hmac.compare_digest((admin_key or "").encode(), expected.encode())


def login_required_api(f):
    """Like flask_login.login_required, but answers 401 instead of redirecting to the login page."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(401, "Unauthorized")
        return f(*args, **kwargs)

    return decorated
