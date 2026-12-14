"""HTTP downloads from source sites. Tests replace `fetch.requests` with a fake."""
import re
from typing import Literal

import requests
from flask import current_app
from loguru import logger

Method = Literal["two_step", "direct"]
FileFormat = Literal["zip"]

TIMEOUT = 30


def _auth_header(auth: str | None = None) -> dict:
    """DOWNLOAD_AUTH (if configured) overrides the per-download auth value."""
    value = current_app.config["DOWNLOAD_AUTH"] or auth
    return {"Authorization": value} if value else {}


def _two_step(link: str, auth: str | None) -> bytes | None:
    """POST `link` (with auth) for JSON {"url": ...}, then GET that URL (without auth: it is a third-party CDN)."""
    try:
        res = requests.post(link, headers=_auth_header(auth), timeout=TIMEOUT)
    except requests.exceptions.RequestException:
        logger.exception(f"Network error requesting {link}")
        return None
    if res.status_code != 200:
        logger.info(f"Failed to get download info from {link}: HTTP {res.status_code}")
        return None
    try:
        url = res.json()["url"]
    except (ValueError, KeyError, TypeError):
        logger.warning(f"Unexpected download info response from {link}: {res.text[:200]!r}")
        return None
    try:
        res2 = requests.get(url, timeout=TIMEOUT)
    except requests.exceptions.RequestException:
        logger.exception(f"Network error downloading {url}")
        return None
    if res2.status_code != 200:
        logger.info(f"Failed to download {url}: HTTP {res2.status_code}")
        return None
    return res2.content


def fetch_torrent(link: str, auth: str) -> bytes | None:
    """Torrent file for a queued book (the link given to /api/book/prepare by the userscript)."""
    return _two_step(link, auth)


def download_file(link: str, method: Method) -> bytes | None:
    if method == "two_step":
        return _two_step(link, None)
    try:
        res = requests.get(link, headers=_auth_header(), timeout=TIMEOUT)
    except requests.exceptions.RequestException:
        logger.exception(f"Network error downloading {link}")
        return None
    if res.status_code != 200:
        logger.info(f"Failed to download file from {link}: HTTP {res.status_code}")
        return None
    return res.content


def direct_download_info(source: str) -> tuple[str, Method, FileFormat] | None:
    """Where to fetch a whole book without BitTorrent, for sources that support it."""
    m = re.match(r"https://nhentai\.net/g/(\d+)", source or "")
    if m:
        return f"https://nhentai.net/api/v2/galleries/{m.group(1)}/download?format=zip", "two_step", "zip"
    return None
