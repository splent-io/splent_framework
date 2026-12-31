"""The periodic jobs of the product's features (splent_framework.schedule).

This step of the factory runs once every feature has loaded, so each job's
command can be checked against the commands its feature contributes. A job
that cannot be used is logged as an error and left out; the app still
starts. When the scheduler is on, the processes that serve requests start
it with the first request each answers, the readiness probe included.
"""

from __future__ import annotations

import logging
import os
import threading

from splent_framework import schedule
from splent_framework.instances.settings import VARIABLE, instances_on
from splent_framework.managers.config_manager import resolve_config_name
from splent_framework.managers.health_manager import register_readiness_listener

logger = logging.getLogger(__name__)

_start_lock = threading.Lock()


class ScheduleManager:
    @staticmethod
    def init_app(app, config_name: str | None = None) -> schedule.ScheduleState:
        commands = {
            short: [command.name for command in found if command.name]
            for short, found in app.extensions.get(
                "splent_feature_commands", {}
            ).items()
        }
        built = schedule.build_schedule(
            app.extensions.get(schedule.DECLARED, {}),
            app.extensions.get(schedule.DECLARED_BY_PRODUCT),
            commands,
        )
        for error in built.errors:
            logger.error("[schedule] %s The job is left out.", error)
        enabled = schedule.enabled_for(resolve_config_name(config_name))
        if instances_on(app) and not app.config.get(VARIABLE):
            # The front has nothing of its own: each instance runs its jobs.
            enabled = False
        try:
            zone, zone_name = schedule.zone_for(app)
        except schedule.TimezoneError as exc:
            logger.error("[schedule] SCHEDULE_TIMEZONE: %s The jobs run on UTC.", exc)
            zone, zone_name = schedule.UTC, "UTC"
        state = schedule.ScheduleState(
            built,
            enabled,
            store_factory=lambda: schedule.store_for(app),
            zone=zone,
            zone_name=zone_name,
        )
        app.extensions[schedule.EXTENSION] = state
        if enabled and built.jobs:
            # Any request starts it, and so does the readiness probe, which
            # the health middleware answers before any request hook: a site
            # nobody visits still has its container's healthcheck.
            app.before_request(lambda: start_once(app))
            register_readiness_listener("schedule", lambda failed: start_once(app), app)
        return state


def start_once(app) -> None:
    """Start this process's scheduler, the first time it is asked."""
    state = schedule.state_of(app)
    pid = os.getpid()
    if state is None or state._started_in == pid:
        return
    with _start_lock:
        if state._started_in == pid:
            return
        state._started_in = pid

    def report(job, outcome):
        from splent_framework.observability import report_degraded

        with app.app_context():
            report_degraded(
                job.short,
                f"The scheduled job {job.name} did not end well.",
                job=job.id,
                status=outcome["status"],
                exit=outcome["exit"],
                seconds=outcome["seconds"],
                tail=outcome["tail"][-10:],
            )

    def run():
        # The store is made here, not in the request: a Redis that does not
        # answer delays this thread, never the visitor.
        scheduler = schedule.Scheduler(
            state.schedule,
            state.store,
            report=report,
            tick=schedule.TICK,
            ttl=schedule.TTL,
            zone=state.zone,
            environ={VARIABLE: name} if (name := app.config.get(VARIABLE)) else None,
        )
        state._scheduler = scheduler
        scheduler.run_forever()

    threading.Thread(target=run, name="splent-scheduler", daemon=True).start()
