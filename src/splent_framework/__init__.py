__all__ = ["create_splent_app"]


def __getattr__(name):
    # Importing any splent_framework module runs this file first. Loading the
    # app factory here pulled Flask, SQLAlchemy and Alembic into every import,
    # so it is loaded when asked for.
    if name == "create_splent_app":
        from splent_framework.app_factory import create_splent_app

        return create_splent_app
    raise AttributeError(f"module 'splent_framework' has no attribute {name!r}")
