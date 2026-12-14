# Book Manager

Self-hosted manager and reader for image-based books (galleries). Books are downloaded through
qBittorrent and read in a PWA reader. It is a refactor that merges the earlier Download_Tool and
Book_reader projects.

Books are usually added with the Tampermonkey userscript [`tools/nhentai.js`](tools/nhentai.js), which
calls this server's API with the admin key.

## Services

`docker compose up -d` starts:

| Service        | What it does                                                                  |
|----------------|-------------------------------------------------------------------------------|
| `book_manager` | Web UI and API (host port **6756**). Runs database migrations on start.       |
| `book_worker`  | Background jobs: watches qBittorrent, finishes downloads, processes the queue. |
| `qbittorrent`  | Downloads torrents (WebUI on port 8082).                                      |
| `mariadb`      | Database.                                                                      |
| `redis`        | Login sessions.                                                                |

`book_manager` and `book_worker` use the same image, `littleorange666/book_manager:<version>`.

## Setup

Run these on the Linux host that will serve the app (Docker and Docker Compose required).

1. Clone the repository:
   ```bash
   git clone https://github.com/LittleOrange666/Book_Manager
   cd Book_Manager
   ```
2. Create `.env` next to `docker-compose.yml` (see [Configuration](#configuration)). Generate the
   secrets with, for example, `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`.
3. Set the qBittorrent WebUI password and start everything:
   ```bash
   pip install docker requests
   python3 init.py
   ```
   `init.py` starts a temporary qBittorrent container, replaces its temporary password with a random
   one, prints it, and runs `docker compose up -d`. Put the printed password into `.env` as
   `WEBUI_PASSWORD` (then run `docker compose up -d` again).
4. Open `http://<host>:6756`. To create the first account, start with `ALLOW_SIGNUP=true`, sign up,
   then turn it off again. Admin rights (`users.is_admin`) are set directly in the database; there
   is no UI for them.

## Configuration

`.env` values used by `docker-compose.yml`:

| Variable            | Required | Meaning                                                                                   |
|---------------------|----------|-------------------------------------------------------------------------------------------|
| `WEBUI_PASSWORD`    | yes      | qBittorrent WebUI password (user `admin`).                                                |
| `ADMIN_KEY`         | yes      | Key the userscript sends to add/delete books. Empty disables key access (only logged-in admins can write). |
| `DB_PASSWORD`       | yes      | MariaDB password for the app user.                                                       |
| `DB_ROOT_PASSWORD`  | yes      | MariaDB root password.                                                                    |
| `FLASK_SECRET_KEY`  | yes      | Signs login sessions. Keep it stable, or everyone is logged out.                          |
| `BOOK_PATH`         | yes      | Host directory for the library (shared by qBittorrent and the app).                       |
| `SEED_PATH`         | yes      | Host directory where uploaded `.torrent` files are kept.                                  |
| `DOWNLOAD_AUTH`     | no       | Authorization header for fetching torrents from the source site; overrides the per-book value. |
| `ALLOW_SIGNUP`      | no       | `true` enables `/signup`. Default `false`.                                                |
| `CLEAN_UNCOMPLETED` | no       | `true`: on worker start, drop every unfinished download. Default `false`.                 |

Example:

```ini
WEBUI_PASSWORD=...
ADMIN_KEY=...
DB_PASSWORD=...
DB_ROOT_PASSWORD=...
FLASK_SECRET_KEY=...
BOOK_PATH=./books
SEED_PATH=./seeds
ALLOW_SIGNUP=false
```

After changing `.env`, run `docker compose up -d` (a plain restart does not pick up new values).

## Upgrading

```bash
git pull
docker compose pull
docker compose up -d
```

The web service upgrades the database schema automatically on start, and the worker waits until it
is done. **Back up the database first**:

```bash
docker compose exec -T mariadb sh -c 'mariadb-dump -uroot -p"$MYSQL_ROOT_PASSWORD" bookmanager' > backup.sql
```

Upgrading from 1.6.x to 1.7.0:

- A database without migration history is recognised and upgraded in place; books, users and
  queued downloads are kept. Existing plain-text passwords keep working and are hashed on the
  next login.
- Background jobs moved to the new `book_worker` service; use the new `docker-compose.yml`.
- Signup is now off unless `ALLOW_SIGNUP=true` (it used to be allowed on direct, non-proxied access).

## Development

Tests need only Python 3.12 (no Docker, database or qBittorrent):

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt   # Windows: .venv\Scripts\python
.venv/bin/python -m pytest
```

- `python tools/test_run.py` runs the app and worker locally against `docker-compose-test.yml`
  (qBittorrent + MariaDB). gunicorn needs Linux or WSL.
- Schema changes go through Alembic migrations in `migrations/`; see [CLAUDE.md](CLAUDE.md) for the
  commands and an architecture overview.
- Release (Windows/PowerShell): `.\build_release.ps1 <version>` regenerates `static/sw.js`, builds the
  image and pushes it to Docker Hub; then update the image tag in `docker-compose.yml`.
