from datetime import timedelta

from flask import Flask
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

from . import config as config_module


def create_app(config: dict | None = None) -> Flask:
    """Build the Flask app. `config` defaults to config.from_env(); tests pass their own dict."""
    app = Flask(__name__, static_url_path='', static_folder='../static', template_folder='../templates')
    app.config.update(config if config is not None else config_module.from_env())
    app.config.update(
        SESSION_COOKIE_NAME="BookManagerSession",
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_PERMANENT=True,
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        REMEMBER_COOKIE_DURATION=timedelta(days=30),
    )
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_host=1)
    CORS(app, resources={r"/api/*": {"origins": "*"}})
    _init_session(app)

    from . import api, auth, views
    from .extensions import db, migrate
    db.init_app(app)
    # render_as_batch: SQLite cannot ALTER columns in place; compare_type: autogenerate sees type changes.
    migrate.init_app(app, db, directory=str(config_module.BASE_PATH / "migrations"),
                     render_as_batch=True, compare_type=True)
    auth.init_app(app)
    app.register_blueprint(views.bp)
    app.register_blueprint(api.bp)
    return app


def _init_session(app: Flask):
    backend = app.config["SESSION_BACKEND"]
    if backend == "cookie":
        return  # Flask's built-in signed-cookie session
    if backend != "redis":
        raise ValueError(f"Unknown SESSION_BACKEND {backend!r}")
    import redis
    from flask_session import Session
    app.config.update(
        SESSION_TYPE="redis",
        SESSION_REDIS=redis.StrictRedis(host=app.config["REDIS_HOST"]),
        SESSION_KEY_PREFIX="session:",
        SESSION_USE_SIGNER=True,  # existing session cookies are signed; dropping this would log everyone out
    )
    Session(app)
