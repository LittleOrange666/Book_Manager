# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Book Manager is a self-hosted Flask app that downloads image-based books (galleries) via qBittorrent and serves them in a PWA reader. It is a refactor that merged two earlier projects (Download_Tool + Book_reader). Books are added remotely by the Tampermonkey userscript `tools/nhentai.js`, which calls this server's API with an admin key.

## Commands

There is no linter or build step for the Python code.

- **Tests:** in a venv (`python -m venv .venv`, `.venv\Scripts\python -m pip install -r requirements-dev.txt`), run `.venv\Scripts\python -m pytest` (single file: `python -m pytest tests/test_downloader.py`; single test: `python -m pytest tests/test_downloader.py::TestScanTorrents::test_finished_torrent_completes_book`). No Docker, Redis, DB server or qBittorrent needed: `tests/conftest.py` sets env vars *before* importing `modules` (config is read at import), uses a fresh SQLite schema per test, swaps the Redis session for cookie sessions, and replaces `downloader.qbt_client` / `downloader.requests` with fakes (`qbt`, `http` fixtures). Record a known, not-yet-fixed bug as a `@pytest.mark.xfail` test; with `xfail_strict = true`, fixing it makes the test XPASS and fail, so remove the marker in the same change. `main.py` cannot be imported on Windows (gunicorn needs `fcntl`), so keep testable startup logic in `modules/`.
- **Full stack (production-like):** `docker compose up -d` — runs qBittorrent, the app image `littleorange666/book_manager:<version>`, MariaDB and Redis. Needs a `.env` with `WEBUI_PASSWORD`, `ADMIN_KEY`, `DB_PASSWORD`, `DB_ROOT_PASSWORD`, `FLASK_SECRET_KEY`, `BOOK_PATH`, `SEED_PATH`, optional `DOWNLOAD_AUTH`. App is exposed on host port 6756.
- **Local dev run:** `python tools/test_run.py` — stops the main compose stack, starts `docker-compose-test.yml` (qBittorrent + MariaDB only, no Redis), then runs `main.py` on port 6756 with env pointing at localhost. Requires `python-dotenv` (not in requirements.txt) and a Redis on localhost (sessions are Redis-backed).
- **First-time setup:** `python3 init.py` — spins up a temporary qBittorrent container to set the WebUI password, then `docker compose up -d`.
- **Dependencies:** `requirements.txt` pins direct dependencies to exact versions (the release build uses `--no-cache`, so unpinned deps would change on every build). Bump deliberately and rerun the tests.
- **Release:** `.\build_release.ps1 <version>` (e.g. `1.6.5`) — runs `tools/prebuild.py v<version>` to regenerate `static/sw.js`, builds the Docker image with `--no-cache`, and pushes it to Docker Hub. Bump the image tag in `docker-compose.yml` to match (past version commits touch `docker-compose.yml` and `static/sw.js` together).
- **Migrating an old library:** `python tools/migrate.py` — PUTs existing book dirs into `/api/book` (old `names.json` / `codes.json` format).

## Architecture

**Startup (`main.py`)**: logs into qBittorrent (`downloader.init()`; aborts if login fails), runs `db.create_all()` then `datas.ensure_schema()` (no migration tool — `create_all` never alters existing tables, so column changes need a hand-written patch in `ensure_schema`), prunes DB rows whose book dir is missing (`downloader.prune_missing_books`, which refuses to run when the library dir is missing/empty, i.e. probably not mounted), optionally cleans incomplete downloads when `CLEAN_UNCOMPLETED=true`, starts `downloader.background_worker` in a daemon thread *in the gunicorn master*, then serves via an embedded gunicorn (`StandaloneApplication`, 4 workers). Because the master already holds DB connections when it forks, the `post_fork` hook `datas.reset_pool_after_fork` gives each worker a fresh pool.

**Modules (`modules/`)** — each registers onto the shared `server.app` at import time; the `init()` functions are mostly no-ops kept for import ordering.
- `server.py` — Flask app, CORS on `/api/*`, `ProxyFix`, Redis-backed `flask_session`. Static files are served from the URL root (`static_url_path=''`), so `static/main.js` is `/main.js`.
- `constants.py` — paths from env (`BOOK_PATH`, `DATA_PATH`, `SEED_PATH`) resolved relative to the repo root; `inner_book_path=/downloads` is the path *inside the qBittorrent container*, used as the torrent save path.
- `datas.py` — SQLAlchemy models `Book`, `User`, `Download`. DB is MySQL/MariaDB if `MYSQL_*` env set, else Postgres if `POSTGRES_*` set, else SQLite in `data/data.sqlite`. `SessionContext()` gives a standalone session for use outside requests (the background worker).
- `api.py` — flask-restx `Api` at prefix `/api`, Swagger docs at `/api-docs`. Write endpoints use `check_admin()`: allowed if the logged-in user is admin, or if the request's `admin_key` matches `ADMIN_KEY` (key access is disabled when `ADMIN_KEY` is empty). There is no UI to grant `is_admin`; it is set directly in the DB. Read endpoints use `login_required_api`.
- `route.py` — HTML pages and `/image/<dirname>/<filename>`, `/icon/<dirname>`. `/signup` is refused when `X-Forwarded-For` is present (signup only works on direct, non-proxied access).
- `login.py` — flask-login wrapper; user id is the username.
- `downloader.py` — all qBittorrent and filesystem logic (see below).

**Download lifecycle** (the part that spans several files):
1. `POST /api/book` uploads a `.torrent` → `start_download()` adds it to qBittorrent into `/downloads/<uid>_<uuidhex>` and inserts a `Book(completed=False, torrent_hash=...)` (hash stored uppercase; qBittorrent reports lowercase). It returns False if qBittorrent refuses the torrent (API 502) and raises ValueError for an invalid torrent (API 400). Re-adding an existing `uid` replaces it, but a *completed* old copy is only removed after the new torrent was accepted.
2. `POST /api/book/prepare` instead stores a `Download` row (link + auth) and leaves any existing book alone; `scan_downloads()` later POSTs to the link to get a torrent URL and then calls `start_download()` inside a savepoint. Any failure backs off 60s and blocks the rest of the queue.
3. `background_worker()` loops every 10s: `scan_torrents()` detects finished torrents (`state_enum.is_complete`, which includes `pausedUP`/`stoppedUP`), deletes the torrent, and calls `resolve()`, which lifts `TMP_DIR` or a single inner directory into the book dir, generates `icon.ico` from the first image, and sets `completed=True`. A resolve error is logged and the book still marked completed (the torrent is already gone). Errored/missing torrents delete the `Book` row; torrents not tracked in the DB are deleted from qBittorrent.
4. Torrents stalled for `BREAK_THRESHOLD` (15) consecutive scans trigger `force_download()`, which fetches a zip directly from the source site (only nhentai URLs are recognised in `force_download_info`) into `TMP_DIR` and resolves it; otherwise the torrent is moved to the bottom of the queue.

Only `completed=True` books appear in `/api/index` and `/api/book`. Index order is `Book.id desc`; `/api/book/pull` re-inserts a book to give it a new id, moving it to the top.

**Frontend (`static/`, `templates/`)**: Jinja templates are thin shells extending `base.html`; pages are rendered client-side by jQuery/vanilla JS (`index.js`, `book.js`) calling the JSON API. `main.js` registers the service worker. `static/sw.js` is **generated** by `tools/prebuild.py` (cache name = version, asset list = every file under `static/`) — edit the template inside `prebuild.py`, not `sw.js`, and rerun it when static files are added or removed.

## Gotchas

- Image page order: `/api/book` sorts files numerically by stem and falls back to directory order if any stem is non-numeric.
- `@login_required` must go *below* `@app.route` (closer to the function); placed above, Flask registers the undecorated function and the route is left unprotected.
- Passwords are werkzeug hashes (`scrypt:`/`pbkdf2:` prefix). Legacy plain-text rows are still accepted and rehashed on the next successful login.
- Serve book files only through `send_from_directory(constants.book_path, ...)`; never join URL parts onto `book_path` directly (path traversal). In the frontend, build DOM from API data with `.attr()`/`textContent`, not string-concatenated HTML (file names come from torrents).
- The Dockerfile copies only `main.py`, `modules/`, `templates/`, `static/` — new top-level files needed at runtime must be added there.
