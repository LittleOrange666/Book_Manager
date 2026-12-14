import os
import shutil
import threading

from gunicorn.app.base import BaseApplication
from loguru import logger

from modules import server, datas, constants, route, api, downloader, login

app = server.app

do_clean = os.getenv("CLEAN_UNCOMPLETED", "false").lower() == "true"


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
    if not downloader.init():
        print("Failed to initialize downloader module.")
        return
    with app.app_context():
        datas.db.create_all()
        datas.ensure_schema()
        if not constants.admin_key:
            logger.warning("ADMIN_KEY is not set: write APIs are restricted to logged-in admin users.")
        login.init()
        api.init()
        route.init()
        if do_clean:
            bads = datas.Book.query.filter_by(completed=False).all()
            for bad in bads:
                try:
                    torrent = downloader.qbt_client.torrents_info(hashes=bad.torrent_hash)
                    if torrent and torrent[0].state in ['uploading', 'pausedUP', 'queuedUP', 'stalledUP',
                                                        'checkingUP']:
                        downloader.qbt_client.torrents_delete(hashes=bad.torrent_hash)
                        downloader.resolve(datas.db.session, bad.uid)
                        continue
                except Exception as e:
                    logger.error(f"Error checking torrent status for {bad.title} - {bad.uid}: {e}")
                path = constants.book_path / bad.dirname
                if path.exists() and path.is_dir():
                    shutil.rmtree(path)
                hash_val = bad.torrent_hash
                if hash_val:
                    try:
                        downloader.qbt_client.torrents_delete(hashes=hash_val)
                    except Exception as e:
                        logger.error(f"Error deleting uncompleted torrent for {bad.title} - {bad.uid}: {e}")
                logger.info(f"Removing uncompleted book record: {bad.title} - {bad.uid}")
                datas.db.session.delete(bad)
            for last in downloader.qbt_client.torrents.info.all():
                last.delete()
        others = datas.Book.query.filter_by(completed=True).all()
        for item in others:
            path = constants.book_path / item.dirname
            if not path.exists() or not path.is_dir():
                logger.info(f"Removing missing book record: {item.title} - {item.uid}")
                datas.db.session.delete(item)
        datas.db.session.commit()
    threading.Thread(target=downloader.background_worker, daemon=True).start()
    port = os.environ.get('SERVER_PORT', '5000')
    options = {
        'bind': '%s:%s' % ('[::]', str(port)),
        'workers': 4,
        'timeout': 120,
    }
    StandaloneApplication(app, options).run()


if __name__ == '__main__':
    main()
