"""Checks how the product runs its background tasks, when it starts.

The executor itself is made on first use (``splent_framework.tasks``).
This step of the factory reads TASKS_MODE once every layer of the config
is in, so a typo, an rq mode without rq installed or without a Redis
stops the app at start instead of at the first upload. In rq mode it also
makes ``/readyz`` depend on that Redis.
"""

import logging

from splent_framework.health import register_readiness_check
from splent_framework.tasks.dispatch import state_of

logger = logging.getLogger(__name__)


class TaskManager:
    @staticmethod
    def init_app(app):
        state = state_of(app)
        if state.settings.mode == "rq":
            register_readiness_check("tasks", lambda: state_of(app).backend.ping(), app)
        logger.debug("Background tasks run in %s mode.", state.settings.mode)
        return state
