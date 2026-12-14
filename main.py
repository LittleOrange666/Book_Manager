import os
import threading

from gunicorn.app.base import BaseApplication
from loguru import logger

from modules import create_app, jobs, library, models, qbt
from modules.extensions import db


class StandaloneApplication(BaseApplication):
    def __init__(self, app, options=None):
        self.options = options or {}
        self.application = app
        super().__init__()

    def load_config(self):
        config_data = {key: value for key, value in self.options.items()
                       if key in self.cfg.settings and value is not None}
        for key, value in config_data.items():
            self.cfg.set(key.lower(), value)

    def load(self):
        return self.application


def main():
    app = create_app()
    with app.app_context():
        if not qbt.check_login():
            logger.error("Failed to log in to qBittorrent.")
            return
        db.create_all()
        models.ensure_schema()
        if not app.config["ADMIN_KEY"]:
            logger.warning("ADMIN_KEY is not set: write APIs are restricted to logged-in admin users.")
        if app.config["CLEAN_UNCOMPLETED"]:
            jobs.run_cycle(jobs.clean_uncompleted)
        jobs.run_cycle(library.prune_missing_books)
    threading.Thread(target=jobs.run_forever, args=(app,), daemon=True).start()
    options = {
        'bind': f"[::]:{os.environ.get('SERVER_PORT', '5000')}",
        'workers': 4,
        'timeout': 120,
        # The master already used the DB (startup + background thread) before forking.
        'post_fork': lambda server, worker: models.dispose_pool(app),
    }
    StandaloneApplication(app, options).run()


if __name__ == '__main__':
    main()
