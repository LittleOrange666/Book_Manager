"""Configuration, read from environment variables once, when the app is created.

Everything lands in `app.config`; code reads it through `current_app.config[...]`, never from
os.environ directly, so tests can build an app from a plain dict.
"""
import os
import secrets
from pathlib import Path, PurePosixPath

BASE_PATH = Path(__file__).resolve().parent.parent


def _database(env, data_path: Path) -> dict:
    for prefix, driver in (("MYSQL", "mysql+pymysql"), ("POSTGRES", "postgresql+psycopg2")):
        keys = [f"{prefix}_{k}" for k in ("DB", "USER", "PASSWORD", "HOST")]
        if all(k in env for k in keys):
            db, user, password, host = (env[k] for k in keys)
            return {
                "SQLALCHEMY_DATABASE_URI": f"{driver}://{user}:{password}@{host}/{db}",
                "SQLALCHEMY_ENGINE_OPTIONS": {"pool_pre_ping": True},
            }
    return {"SQLALCHEMY_DATABASE_URI": "sqlite:///" + str(data_path / "data.sqlite")}


def from_env(env=None) -> dict:
    env = os.environ if env is None else env
    data_path = BASE_PATH / env.get("DATA_PATH", "./data")
    seed_path = BASE_PATH / env.get("SEED_PATH", "./seeds")
    return {
        "SECRET_KEY": env.get("FLASK_SECRET_KEY") or secrets.token_urlsafe(33),
        # Library on this machine / inside this container.
        "BOOK_PATH": BASE_PATH / env.get("BOOK_PATH", "./books"),
        "DATA_PATH": data_path,
        # Where .torrent files are archived; None disables archiving.
        "SEED_PATH": seed_path if "SEED_PATH" in env and seed_path.exists() else None,
        # The library as seen from inside the qBittorrent container (torrent save path).
        "QBT_BOOK_PATH": PurePosixPath(env.get("QBT_BOOK_PATH", "/downloads")),
        "QBT": {
            "host": env.get("WEBUI_HOST", "localhost"),
            "port": int(env.get("WEBUI_PORT", "8082")),
            "username": env.get("WEBUI_USER", "admin"),
            "password": env.get("WEBUI_PASS", "adminmeow"),
        },
        "ADMIN_KEY": env.get("ADMIN_KEY", ""),
        "DOWNLOAD_AUTH": env.get("DOWNLOAD_AUTH") or None,
        "CLEAN_UNCOMPLETED": env.get("CLEAN_UNCOMPLETED", "false").lower() == "true",
        # Self-service account creation (/signup); off unless explicitly enabled.
        "ALLOW_SIGNUP": env.get("ALLOW_SIGNUP", "false").lower() == "true",
        # "redis" (default, needs REDIS_HOST) or "cookie" (Flask's signed-cookie sessions).
        "SESSION_BACKEND": env.get("SESSION_BACKEND", "redis"),
        "REDIS_HOST": env.get("REDIS_HOST", "localhost"),
        **_database(env, data_path),
    }
