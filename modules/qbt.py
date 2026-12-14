"""Access to the qBittorrent WebUI client.

The client is created lazily per app (it logs in on first request) and stored in
`app.extensions["qbt"]`; tests put a fake there.
"""
import qbittorrentapi
from flask import current_app
from loguru import logger

EXTENSION_KEY = "qbt"


def client():
    c = current_app.extensions.get(EXTENSION_KEY)
    if c is None:
        c = qbittorrentapi.Client(**current_app.config["QBT"])
        current_app.extensions[EXTENSION_KEY] = c
    return c


def check_login() -> bool:
    try:
        client().auth_log_in()
    except qbittorrentapi.APIError as e:
        logger.error(f"qBittorrent login failed: {e}")
        return False
    return True
