from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event, inspect, text


def create_db_engine(url: str) -> Engine:
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _set_pragmas(connection, _record):
        cursor = connection.cursor()
        # SQLite ignores foreign keys unless asked, per connection.
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA secure_delete=ON")  # overwrite deleted rows with zeros
        cursor.close()

    return engine


def migrate(engine: Engine) -> None:
    """Bring the database to the newest version, keeping its contents."""
    tables = inspect(engine).get_table_names()
    if tables and "alembic_version" not in tables:
        raise RuntimeError(
            "This database was made by an older version that held no real data yet. "
            "Remove it and start again: docker compose down --volumes"
        )
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with engine.connect() as connection:
        # Rebuilding a table drops the old one. With foreign keys on, that would delete
        # every row that refers to it. SQLite only switches them outside a transaction.
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        try:
            connection.exec_driver_sql("BEGIN")
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            if connection.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise RuntimeError("The update would break the database, so it was not done.")
            connection.commit()
        finally:
            connection.rollback()
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()


def wipe(engine: Engine) -> None:
    """Remove every table and leave nothing readable in the files on disk."""
    with engine.connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=OFF"))
        for table in inspect(connection).get_table_names():
            connection.execute(text(f'DROP TABLE "{table}"'))
        connection.commit()
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.commit()
    raw = engine.raw_connection()
    try:
        raw.driver_connection.isolation_level = None
        raw.execute("VACUUM")
        raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        raw.detach()
        raw.close()
