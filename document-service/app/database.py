from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def make_database(url: str):
    """One engine per application, a new session per operation."""
    options = {"check_same_thread": False} if url.startswith("sqlite") else {}
    # pool_pre_ping replaces connections broken by a database restart.
    engine = create_engine(url, connect_args=options, pool_pre_ping=True)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)
