from pathlib import PurePosixPath

from modules import config


def test_defaults_use_sqlite_and_redis():
    cfg = config.from_env({})
    assert cfg["SQLALCHEMY_DATABASE_URI"].startswith("sqlite:///")
    assert cfg["SQLALCHEMY_DATABASE_URI"].endswith("data.sqlite")
    assert cfg["SESSION_BACKEND"] == "redis"
    assert cfg["ADMIN_KEY"] == ""
    assert cfg["SEED_PATH"] is None
    assert cfg["QBT_BOOK_PATH"] == PurePosixPath("/downloads")
    assert cfg["CLEAN_UNCOMPLETED"] is False
    assert cfg["ALLOW_SIGNUP"] is False


def test_mysql_wins_over_postgres():
    env = {"MYSQL_DB": "d", "MYSQL_USER": "u", "MYSQL_PASSWORD": "p", "MYSQL_HOST": "h:3306",
           "POSTGRES_DB": "d", "POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_HOST": "h"}
    cfg = config.from_env(env)
    assert cfg["SQLALCHEMY_DATABASE_URI"] == "mysql+pymysql://u:p@h:3306/d"
    assert cfg["SQLALCHEMY_ENGINE_OPTIONS"] == {"pool_pre_ping": True}


def test_postgres_and_partial_mysql():
    env = {"MYSQL_DB": "d", "POSTGRES_DB": "d", "POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_HOST": "h"}
    assert config.from_env(env)["SQLALCHEMY_DATABASE_URI"] == "postgresql+psycopg2://u:p@h/d"


def test_paths_and_qbt(tmp_path):
    env = {"BOOK_PATH": str(tmp_path / "b"), "SEED_PATH": str(tmp_path), "WEBUI_HOST": "qb", "WEBUI_PORT": "9",
           "CLEAN_UNCOMPLETED": "TRUE", "DOWNLOAD_AUTH": "", "ALLOW_SIGNUP": "true"}
    cfg = config.from_env(env)
    assert cfg["BOOK_PATH"] == tmp_path / "b"  # absolute paths are kept as-is
    assert cfg["SEED_PATH"] == tmp_path
    assert cfg["QBT"]["host"] == "qb" and cfg["QBT"]["port"] == 9
    assert cfg["CLEAN_UNCOMPLETED"] is True
    assert cfg["ALLOW_SIGNUP"] is True
    assert cfg["DOWNLOAD_AUTH"] is None


def test_missing_seed_dir_disables_archiving(tmp_path):
    assert config.from_env({"SEED_PATH": str(tmp_path / "nope")})["SEED_PATH"] is None
