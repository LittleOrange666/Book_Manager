"""Background worker: watches qBittorrent and the download queue. Runs as its own service
(docker-compose `book_worker`, same image, `python3 worker.py`); exactly one instance must run.

The web service (main.py) owns schema migrations; the worker waits until the database is current.
"""
import os
import time
from pathlib import Path

from loguru import logger

from modules import create_app, jobs, library, qbt, schema

RETRY_SECONDS = 5


def wait_for(description, check):
    while True:
        try:
            if check():
                return
            logger.info(f"Waiting for {description}...")
        except Exception as e:
            logger.info(f"Waiting for {description}: {e}")
        time.sleep(RETRY_SECONDS)


def main():
    app = create_app()
    with app.app_context():
        wait_for("qBittorrent login", qbt.check_login)
        wait_for("database migrations (run by the web service)", schema.is_current)
        if app.config["CLEAN_UNCOMPLETED"]:
            jobs.run_cycle(jobs.clean_uncompleted)
        jobs.run_cycle(library.prune_missing_books)
    heartbeat = Path(os.environ.get("WORKER_HEARTBEAT", "/tmp/worker_heartbeat"))
    logger.info("Worker started")
    jobs.run_forever(app, heartbeat=heartbeat)


if __name__ == "__main__":
    main()
