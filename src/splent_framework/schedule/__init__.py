"""Periodic jobs that features declare, run by the product's own app.

A feature declares a job in its pyproject.toml, as one of its own commands
and a cron expression (``jobs.py``); the product may change its time or
timeout, or turn it off, in its own pyproject.toml. Nothing is set up on the
host: the web server's processes run the scheduler (``runner.py``), and a
lock in the store (``store.py``) makes exactly one of them lead.

When it runs
    ``SPLENT_SCHEDULER`` in the environment: ``on`` or ``off``. Left out, it
    is on in the production profile and off in any other, so a development
    stack and the tests run nothing on their own.

Where it runs
    In the processes that serve requests. Each starts its loop with the
    first request it answers, or the first readiness probe (the container's
    healthcheck), never in a command or a job's own process. The one that gets the lock leads;
    the others look again every 30 seconds and take over within 90 when the
    leader goes away (a worker restarted, a container replaced).

On what clock
    The cron expressions are times on the product's time zone:
    ``SCHEDULE_TIMEZONE`` (an IANA name such as ``Europe/Madrid``) when it
    sets one, otherwise the site's own ``TIMEZONE``. A name the system does
    not know is logged as an error and the jobs run on UTC. Daylight saving
    runs a job at a fixed time once (``clock.py``).

What an app holds
    ``app.extensions["splent_schedule"]``, a :class:`ScheduleState`: the
    jobs, the ones the product turned off, what could not be used, whether
    the scheduler is on, the time zone, and its store.

``splent schedule:list`` shows the jobs, their next and last runs and the
leader's heartbeat; ``splent schedule:run <id>`` runs one now.
"""

from __future__ import annotations

import logging
import os
import tempfile
from dataclasses import dataclass, field

from splent_framework.schedule.clock import (
    UTC,
    TimezoneError,
    as_utc,
    next_run,
    zone_for,
    zone_named,
)
from splent_framework.schedule.cron import Cron, CronError, parse
from splent_framework.schedule.jobs import (
    DEFAULT_TIMEOUT,
    OFF,
    Job,
    Schedule,
    apply_overrides,
    build_schedule,
    feature_short,
    parse_feature_schedule,
)
from splent_framework.schedule.runner import Scheduler, run_job, splent_command
from splent_framework.schedule.store import FileStore, RedisStore

logger = logging.getLogger(__name__)

#: Where an app keeps its ScheduleState.
EXTENSION = "splent_schedule"

#: The feature tables the boot read, by package name, and the product's
#: (FeatureManager).
DECLARED = "splent_schedule_declared"
DECLARED_BY_PRODUCT = "splent_schedule_product"

#: The variable that turns the scheduler on or off.
SWITCH = "SPLENT_SCHEDULER"

#: Set in a job's environment, so its own app never starts a scheduler.
IN_A_JOB = "SPLENT_SCHEDULED_JOB"

#: Seconds between two looks, and how long a leader holds the lock.
TICK = 30.0
TTL = 90.0

__all__ = [
    "Cron",
    "CronError",
    "DEFAULT_TIMEOUT",
    "EXTENSION",
    "Job",
    "OFF",
    "Schedule",
    "ScheduleState",
    "Scheduler",
    "TimezoneError",
    "apply_overrides",
    "build_schedule",
    "describe",
    "feature_short",
    "parse",
    "parse_feature_schedule",
    "run_job",
    "splent_command",
    "state_of",
    "store_for",
    "zone_for",
    "zone_named",
]


@dataclass
class ScheduleState:
    schedule: Schedule
    enabled: bool
    store_factory: object = None
    #: The clock the cron expressions are read on, and its name.
    zone: object = UTC
    zone_name: str = "UTC"
    _store: object = field(default=None, repr=False)
    _scheduler: Scheduler | None = field(default=None, repr=False)
    _started_in: int | None = field(default=None, repr=False)

    @property
    def store(self):
        if self._store is None:
            self._store = self.store_factory()
        return self._store


def state_of(app) -> ScheduleState | None:
    return app.extensions.get(EXTENSION)


def enabled_for(config_name: str, environ=None) -> bool:
    """Whether the scheduler runs: SPLENT_SCHEDULER, else the profile."""
    environ = os.environ if environ is None else environ
    if environ.get(IN_A_JOB):
        return False
    value = (environ.get(SWITCH) or "").strip().lower()
    if value in ("on", "1", "true", "yes"):
        return True
    if value in ("off", "0", "false", "no"):
        return False
    return config_name == "production"


def store_for(app):
    """The product's Redis when it has one that answers, else the files of
    a folder in the container's temporary directory."""
    product = os.getenv("SPLENT_APP") or app.import_name.split(".")[0]
    config = app.config
    if config.get("SPLENT_INSTANCE"):
        # Each instance has its own jobs, and its own leader.
        product = f"{product}:{config['SPLENT_INSTANCE']}"
    url = (
        config.get("SCHEDULE_REDIS_URL")
        or config.get("TASKS_REDIS_URL")
        or config.get("REDIS_TASKS_URL")
        or config.get("REDIS_URL")
        or os.getenv("REDIS_URL")
        or config.get("REDIS_CACHE_URL")
    )
    if url and not config.get("TESTING"):
        try:
            import redis

            client = redis.Redis.from_url(url, socket_timeout=5)
            client.ping()
            return RedisStore(client, f"splent:schedule:{product}")
        except Exception as exc:  # noqa: BLE001 - the files still work
            logger.warning(
                "[schedule] Redis at %s did not answer (%s); the scheduler "
                "keeps its locks in files, one leader per container.",
                url.split("@")[-1],
                exc,
            )
    folder = config.get("SCHEDULE_DIR") or os.path.join(
        tempfile.gettempdir(), f"splent-schedule-{product}"
    )
    return FileStore(folder)


def describe(app, now=None) -> dict:
    """What ``schedule:list`` shows: every job with its next run and its
    last outcome, and the leader's heartbeat."""
    from datetime import datetime

    state = state_of(app)
    if state is None:
        return {"enabled": False, "jobs": [], "off": [], "errors": [], "leader": None}
    # A naive ``now`` is a time on the jobs' clock; "next" is shown on it.
    now = as_utc(now or datetime.now(UTC), state.zone)
    stored = {}
    store_kind = None
    try:
        store = state.store
        store_kind = store.kind
        stored = store.read()
    except Exception as exc:  # noqa: BLE001 - shown, not raised
        stored = {"error": str(exc)}
    jobs_state = stored.get("jobs", {})

    def row(job, off=False):
        item = {
            "id": job.id,
            "command": "splent " + " ".join(job.argv()),
            "cron": job.cron.text,
            "declared_cron": job.declared_cron,
            "timeout": job.timeout,
            "help": job.help,
            "off": off,
            "next": None
            if off
            else next_run(job.cron, now, state.zone)
            .replace(tzinfo=None)
            .isoformat(timespec="minutes"),
            "last": jobs_state.get(job.id, {}).get("last"),
            "running": False,
        }
        if not off and store_kind:
            try:
                item["running"] = state.store.running(job.id)
            except Exception:  # noqa: BLE001
                pass
        return item

    return {
        "enabled": state.enabled,
        "timezone": state.zone_name,
        "store": store_kind,
        "leader": stored.get("leader"),
        "jobs": [row(job) for job in state.schedule.jobs],
        "off": [row(job, off=True) for job in state.schedule.off],
        "errors": list(state.schedule.errors),
        "store_error": stored.get("error"),
    }
