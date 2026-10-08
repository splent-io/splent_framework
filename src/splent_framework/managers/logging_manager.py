import logging as std_logging
import os
import types
from logging.handlers import RotatingFileHandler

from flask.logging import default_handler

from splent_framework.managers.config_manager import import_product_module


class LoggingManager:
    def __init__(self, app) -> None:
        self.app = app
        self.custom_logging = self._import_custom_logging()

    def setup_logging(self) -> None:
        if self.custom_logging and hasattr(self.custom_logging, "configure_logging"):
            return self.custom_logging.configure_logging(self.app)
        self._default_logging()

    def _import_custom_logging(self) -> types.ModuleType | None:
        module_name = os.getenv("SPLENT_APP", "splent_app")
        return import_product_module(module_name, "logging")

    def _default_logging(self) -> None:
        # app.logger is shared by every app with the same import name, so a
        # second create_app in one process (the tests, a CLI command) must
        # not stack another copy of each handler: every line would be
        # written once per copy, and each file handler keeps a descriptor.
        logger = self.app.logger
        formatter = std_logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        )

        log_path = os.path.abspath(self.app.config.get("LOG_FILE", "app.log"))
        if not any(
            isinstance(h, RotatingFileHandler) and h.baseFilename == log_path
            for h in logger.handlers
        ):
            file_handler = RotatingFileHandler(log_path, maxBytes=10240, backupCount=10)
            file_handler.setLevel(std_logging.ERROR)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)

        if self.app.debug:
            # Flask's own console handler would print every line a second
            # time next to this one.
            logger.removeHandler(default_handler)
            if not any(type(h) is std_logging.StreamHandler for h in logger.handlers):
                stream_handler = std_logging.StreamHandler()
                stream_handler.setLevel(std_logging.INFO)
                stream_handler.setFormatter(formatter)
                logger.addHandler(stream_handler)

        logger.setLevel(std_logging.INFO)
