# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Book Manager is a self-hosted Flask app that downloads image-based books (galleries) via qBittorrent and serves them in a PWA reader. It is a refactor that merged two earlier projects (Download_Tool + Book_reader). Books are added remotely by the Tampermonkey userscript `tools/nhentai.js`, which calls this server's API with an admin key.

## Commands

There is no linter or build step for the Python code.

- **Tests:** in a venv (`python -m venv .venv`, `.venv\Scripts\python -m pip install -r requirements-dev.txt`), run `.venv\Scripts\python -m pytest` (single file: `... -m pytest tests/test_jobs.py`; single test: `... -m pytest "tests/test_jobs.py::TestScanTorrents::test_missing_torrent_removes_book"`). No Docker, Redis, DB server or qBittorrent needed: `tests/conftest.py` builds an app per test with `create_app(config_dict)` (fresh SQLite file, temp `BOOK_PATH`, cookie sessions), puts a `FakeQbt` in `app.extensions["qbt"]` (`qbt` fixture) and replaces `modules.fetch.requests` with `FakeHttp` (`http` fixture). Record a known, not-yet-fixed bug as a `@pytest.mark.xfail` test; with `xfail_strict = true`, fixing it makes the test XPASS and fail, so remove the marker in the same change. `main.py` cannot be imported on Windows (gunicorn needs `fcntl`), so keep testable startup logic in `modules/`.
- **Full stack (production-like):** `docker compose up -d` — runs qBittorrent, the app image `littleorange666/book_manager:<version>` twice (`book_manager`: web; `book_worker`: `python3 worker.py`, background jobs), MariaDB and Redis. Needs a `.env` with `WEBUI_PASSWORD`, `ADMIN_KEY`, `DB_PASSWORD`, `DB_ROOT_PASSWORD`, `FLASK_SECRET_KEY`, `BOOK_PATH`, `SEED_PATH`, optional `DOWNLOAD_AUTH`, `CLEAN_UNCOMPLETED` and `ALLOW_SIGNUP`. App is exposed on host port 6756.
- **Local dev run:** `python tools/test_run.py` — stops the main compose stack, starts `docker-compose-test.yml` (qBittorrent + MariaDB only, no Redis), then runs `worker.py` in the background and `main.py` on port 6756 with env pointing at localhost and `SESSION_BACKEND=cookie`. Needs `python-dotenv` (in requirements-dev.txt) and a Unix-like OS for gunicorn (WSL on Windows).
- **First-time setup:** `python3 init.py` — spins up a temporary qBittorrent container to set the WebUI password, then `docker compose up -d`.
- **Schema changes:** edit `modules/models.py`, then generate a migration against a throwaway SQLite DB at head: `$env:DATA_PATH="<empty temp dir>"; $env:SESSION_BACKEND="cookie"; .venv\Scripts\flask --app modules:create_app db upgrade; .venv\Scripts\flask --app modules:create_app db revision --autogenerate -m "<msg>"`. Review the script in `migrations/versions/` (it must also work on MariaDB; SQLite needs `batch_alter_table`), and keep `tests/test_schema.py` green — it checks that migrations reproduce the models exactly.
- **Dependencies:** `requirements.txt` pins direct dependencies to exact versions (the release build uses `--no-cache`, so unpinned deps would change on every build). Bump deliberately and rerun the tests.
- **Release:** `.\build_release.ps1 <version>` (e.g. `1.6.5`) — runs `tools/prebuild.py v<version>` to regenerate `static/sw.js`, builds the Docker image with `--no-cache`, and pushes it to Docker Hub. Bump the image tag in `docker-compose.yml` to match (past version commits touch `docker-compose.yml` and `static/sw.js` together).
- **Migrating an old library:** `python tools/migrate.py` — PUTs existing book dirs into `/api/book` (old `names.json` / `codes.json` format).

## Architecture

**App factory.** `modules.create_app(config=None)` builds the Flask app; config comes from `modules/config.py:from_env()` (all env vars are read there, once) unless a dict is passed. Code reads settings via `current_app.config[...]` (`BOOK_PATH`, `QBT_BOOK_PATH`, `ADMIN_KEY`, `DOWNLOAD_AUTH`, `SEED_PATH`, `QBT`, ...), never `os.environ`. `SESSION_BACKEND` is `redis` (Flask-Session, needs `REDIS_HOST`) or `cookie`. DB is MySQL/MariaDB if all `MYSQL_*` are set, else Postgres if all `POSTGRES_*`, else SQLite in `DATA_PATH/data.sqlite`. Static files are served from the URL root (`static_url_path=''`), so `static/main.js` is `/main.js`.

**Processes.** Web and background work are separate processes from the same image:
- `main.py` (web): `create_app()`, `schema.upgrade_database()` (Alembic upgrade to head; a pre-migration database that has tables but no `alembic_version` is first stamped `0001_baseline`), then an embedded gunicorn (4 workers) whose `post_fork` hook calls `models.dispose_pool` so workers do not share the master's DB connections. The web service owns migrations.
- `worker.py` (exactly one instance): waits for the qBittorrent login and for `schema.is_current()` (i.e. the web service has migrated), runs optional `jobs.clean_uncompleted` (`CLEAN_UNCOMPLETED=true`) and `library.prune_missing_books` (refuses to run when the library dir is missing/empty, i.e. probably not mounted), then `jobs.run_forever`, which touches `/tmp/worker_heartbeat` each cycle for the compose healthcheck.

**Modules (`modules/`)**, layered roughly bottom-up:
- `extensions.py` (`db`, `login_manager`, `migrate`), `models.py` (`Book`, `User`), `schema.py` (`upgrade_database`), `torrents.py` (pure .torrent parsing; `calculate_torrent_hash` returns uppercase and raises ValueError).
- `qbt.py` — `qbt.client()` lazily creates the qbittorrent-api client in `app.extensions["qbt"]`.
- `library.py` — the on-disk library: `book_dir`, `images` (reading order: numeric by stem, else directory order), `finalize` (flatten a finished download, make `icon.ico`, `mark_ready`), `extract_zip`, `remove_files`, `prune_missing_books`.
- `fetch.py` — HTTP to source sites: `fetch_torrent` / `download_file` (two-step: POST with auth for `{"url": ...}`, then GET that URL *without* auth), `direct_download_info` (only nhentai is recognised).
- `downloads.py` — `start_download`, `prepare_download`; they only flush, the caller commits.
- `jobs.py` — background work (`scan_torrents`, `scan_downloads`, `clean_uncompleted`); each runs via `run_cycle`, which commits, or rolls back and logs on error.
- `auth.py` — flask-login (user id = username), password hashing, `is_admin_request(admin_key)`: logged-in admins pass, otherwise the key must equal `ADMIN_KEY` (key access disabled when it is empty). There is no UI to grant `is_admin`; it is set in the DB. `login_required_api` answers 401 instead of redirecting.
- `api.py` — flask-restx on blueprint `api` (`/api/...`, Swagger at `/api/docs`; `/api-docs` redirects). `views.py` — blueprint `pages`: HTML pages, `/image/<dirname>/<filename>`, `/icon/<dirname>`, `/sw.js`. `/signup` (page and API) answers 403 unless `ALLOW_SIGNUP=true` (default off); the login page only shows the signup button when it is on.

**Book model.** One `books` row per `uid` carries two independent facts: `ready` (readable files exist in `dirname`) and `status` (`models.Status`: `queued` → waiting for the worker to fetch the torrent from `link`/`auth`, ordered by `queued_at`, not before `retry_at`; `downloading` → torrent `torrent_hash` is in qBittorrent; `completed` → no job pending). So a ready book can be queued for re-download and stays readable meanwhile. (Before migration `0003_book_status` this was `Book.completed` plus a separate `downloads` table.)

**Download lifecycle**:
1. `POST /api/book` uploads a `.torrent` → `downloads.start_download()` adds it to qBittorrent with save path `QBT_BOOK_PATH/<uid>_<uuidhex>` and sets the uid's row to not ready / `downloading` with the new `dirname` and `torrent_hash` (uppercase; qBittorrent reports lowercase). Returns False if qBittorrent refuses (API 502); ValueError for an invalid torrent (API 400). A ready old copy's files are only removed after the new torrent was accepted; a running old torrent is deleted first. If anything after the add fails (e.g. the old copy cannot be removed), the new torrent and its files are deleted again before the error propagates, so retries do not pile up untracked torrents and directories.
2. `POST /api/book/prepare` → `prepare_download()` marks the row `queued` (creating a not-ready row for a new uid, dropping any running torrent, keeping a ready copy). `jobs.scan_downloads()` later fetches the torrent and calls `start_download()` inside a savepoint; any failure sets `retry_at` 60s ahead and blocks the rest of the queue.
3. `jobs.run_forever` loops every 10s: `scan_torrents()` checks `downloading` rows; finished torrents (`state_enum.is_complete`, which includes `pausedUP`/`stoppedUP`) are deleted from qBittorrent and `library.finalize()`d (a finalize error is logged and the book marked ready anyway — the torrent is already gone). Errored/missing torrents delete the row; torrents no `downloading` row refers to are deleted from qBittorrent.
4. A torrent stalled for `BREAK_THRESHOLD` (15) consecutive scans triggers `jobs.force_download()` (zip from the source site into `TMP_DIR`, then finalize); otherwise it is moved to the bottom of the queue.

Only `ready` books appear in `/api/index`, `/api/book`, and can be deleted/pulled; the index's `downloads` / `download_infos` counts are rows `downloading` / `queued`. Index order is `Book.id desc`; `/api/book/pull` re-inserts the row (all columns) to give it a new id, moving it to the top.

**Frontend (`static/`, `templates/`)**: Jinja templates are thin shells extending `base.html`; pages are rendered client-side by jQuery/vanilla JS (`index.js`, `book.js`) calling the JSON API. `main.js` registers the service worker. `static/sw.js` is **generated** by `tools/prebuild.py` (cache name = version, asset list = every file under `static/`) — edit the template inside `prebuild.py`, not `sw.js`, and rerun it when static files are added or removed.

## Gotchas

- `@login_required` must go *below* `@bp.route` (closer to the function); placed above, Flask registers the undecorated function and the route is left unprotected.
- Passwords are werkzeug hashes (`scrypt:`/`pbkdf2:` prefix). Legacy plain-text rows are still accepted and rehashed on the next successful login.
- Serve book files only through `send_from_directory(current_app.config["BOOK_PATH"], ...)`; never join URL parts onto the library path directly (path traversal). In the frontend, build DOM from API data with `.attr()`/`textContent`, not string-concatenated HTML (file names come from torrents).
- The Dockerfile copies only `main.py`, `worker.py`, `modules/`, `migrations/`, `templates/`, `static/` — new top-level files needed at runtime must be added there.
- The image runs as `app` (uid 1000, the same as qBittorrent's `PUID`), not root. `/app` is root-owned and read-only to it; runtime writes may only go to the mounted `/app/data`, `/app/books`, `/app/seeds`, the `/tmp` tmpfs, or `$HOME` (`/home/app`, where gunicorn keeps its control socket).
