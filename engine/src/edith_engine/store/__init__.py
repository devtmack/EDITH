from .base import Store

__all__ = ["Store", "SqliteStore"]


def __getattr__(name: str):  # lazy so `import edith_engine.store` stays cheap
    if name == "SqliteStore":
        from .sqlite import SqliteStore

        return SqliteStore
    raise AttributeError(name)
