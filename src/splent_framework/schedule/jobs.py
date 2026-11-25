"""The jobs features declare and what the product decides about them.

A feature declares its periodic jobs in its pyproject.toml, one entry per
job, each running one of the feature's own commands::

    [tool.splent.schedule]
    purge = { command = "purge --older-than 90", cron = "30 4 * * *", timeout = 600, help = "Delete what is older than 90 days." }

``command`` is what follows ``splent feature:<name>``, and its first word
must be one of the commands the feature contributes. ``cron`` is a five
field expression (schedule/cron.py). ``timeout`` is in seconds (3600 when
left out). ``help`` says what the job does.

A product decides, in its own pyproject.toml and under the same table, by
the job's id (``<feature>.<job>``)::

    [tool.splent.schedule]
    "notes.purge" = "0 5 * * 0"                        # another time
    "mail.retry" = "off"                               # never
    "backup.daily" = { cron = "0 2 * * *", timeout = 7200 }

Nothing here needs Flask or an app: the CLI checks the same declarations
in product:validate and when a feature is released.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field, replace

from splent_framework.schedule.cron import Cron, CronError, parse

#: What a job may be called: it is part of its id and of its lock's name.
NAME = re.compile(r"[a-z0-9][a-z0-9-]*\Z")

#: The fields a feature's entry may carry.
FIELDS = ("command", "cron", "timeout", "help")

#: The fields a product's override may carry, as a table.
OVERRIDE_FIELDS = ("cron", "timeout")

#: Seconds a job may run when its declaration says nothing.
DEFAULT_TIMEOUT = 3600

#: What a product writes to turn a job off.
OFF = "off"


def feature_short(name: str) -> str:
    """``mail`` for ``splent_feature_mail``: the name of its CLI group."""
    return (
        name[len("splent_feature_") :] if name.startswith("splent_feature_") else name
    )


@dataclass(frozen=True)
class Job:
    """One periodic job of one feature."""

    feature: str  # the package, splent_feature_mail
    name: str  # retry
    command: str  # what follows ``splent feature:<short>``
    cron: Cron
    timeout: int = DEFAULT_TIMEOUT
    help: str = ""
    declared_cron: str = ""  # the feature's, when the product changed it

    @property
    def short(self) -> str:
        return feature_short(self.feature)

    @property
    def id(self) -> str:
        return f"{self.short}.{self.name}"

    def argv(self) -> list[str]:
        """The arguments of ``splent`` that run it."""
        return [f"feature:{self.short}", *shlex.split(self.command)]


@dataclass
class Schedule:
    """Every job of a product, as it runs."""

    jobs: list[Job] = field(default_factory=list)
    off: list[Job] = field(default_factory=list)  # turned off by the product
    errors: list[str] = field(default_factory=list)

    def find(self, job_id: str) -> Job | None:
        for job in self.jobs + self.off:
            if job.id == job_id:
                return job
        return None


def parse_feature_schedule(
    feature: str, raw, commands=None
) -> tuple[list[Job], list[str]]:
    """The jobs ``feature`` declares in ``raw`` (its [tool.splent.schedule]),
    and what is wrong with the entries that cannot be used.

    ``commands`` are the names of the feature's commands; given, a job whose
    command is not one of them is refused. None skips that check.
    """
    if raw is None:
        return [], []
    if not isinstance(raw, dict):
        return [], [f"{feature}: [tool.splent.schedule] must be a table of jobs."]
    jobs: list[Job] = []
    errors: list[str] = []
    known = None if commands is None else sorted(set(commands))
    for name, entry in raw.items():
        where = f"{feature}: job {name!r}"
        if not isinstance(name, str) or not NAME.match(name):
            errors.append(
                f"{where}: a job's name is lowercase letters, digits and dashes, "
                "starting with a letter or a digit."
            )
            continue
        if not isinstance(entry, dict):
            errors.append(f"{where} must be a table with command and cron.")
            continue
        unknown = sorted(set(entry) - set(FIELDS))
        if unknown:
            errors.append(
                f"{where} has {', '.join(unknown)}, which a job does not take "
                f"(it takes {', '.join(FIELDS)})."
            )
            continue
        command = entry.get("command")
        if not isinstance(command, str) or not command.strip():
            errors.append(f"{where} needs a command, one of the feature's own.")
            continue
        try:
            words = shlex.split(command)
        except ValueError as exc:
            errors.append(f"{where}: its command cannot be read ({exc}).")
            continue
        if known is not None and words[0] not in known:
            listed = ", ".join(known) if known else "none"
            errors.append(
                f"{where} runs {words[0]!r}, which is not one of the feature's "
                f"commands ({listed})."
            )
            continue
        try:
            cron = parse(entry.get("cron"))
        except CronError as exc:
            errors.append(f"{where}: {exc}")
            continue
        timeout = entry.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
            errors.append(f"{where}: timeout is a whole number of seconds, 1 or more.")
            continue
        help_text = entry.get("help", "")
        if not isinstance(help_text, str):
            errors.append(f"{where}: help is a string.")
            continue
        jobs.append(
            Job(
                feature=feature,
                name=name,
                command=command.strip(),
                cron=cron,
                timeout=timeout,
                help=help_text,
            )
        )
    return jobs, errors


def apply_overrides(jobs: list[Job], raw) -> Schedule:
    """``jobs`` as the product's [tool.splent.schedule] decides: another
    time, another timeout, or off."""
    schedule = Schedule()
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        schedule.jobs = list(jobs)
        schedule.errors.append(
            "The product's [tool.splent.schedule] must be a table of job ids."
        )
        return schedule
    by_id = {job.id: job for job in jobs}
    for job_id in raw:
        if job_id not in by_id:
            listed = ", ".join(sorted(by_id)) or "none"
            schedule.errors.append(
                f"The product's [tool.splent.schedule] names {job_id!r}, which no "
                f"feature declares (the jobs are: {listed})."
            )
    for job in jobs:
        decided = raw.get(job.id)
        if decided is None:
            schedule.jobs.append(job)
            continue
        changed, error = _override(job, decided)
        if error:
            schedule.errors.append(f"The product's {job.id!r}: {error}")
            schedule.jobs.append(job)
        elif changed is None:
            schedule.off.append(job)
        else:
            schedule.jobs.append(changed)
    return schedule


def _override(job: Job, decided) -> tuple[Job | None, str | None]:
    """(the job as decided or None when off, the error)."""
    if isinstance(decided, str):
        if decided.strip().lower() == OFF:
            return None, None
        decided = {"cron": decided}
    if not isinstance(decided, dict):
        return job, 'write "off", a cron expression, or a table with cron and timeout.'
    unknown = sorted(set(decided) - set(OVERRIDE_FIELDS))
    if unknown:
        return job, (
            f"{', '.join(unknown)} cannot be overridden (only "
            f"{', '.join(OVERRIDE_FIELDS)})."
        )
    changes: dict = {}
    if "cron" in decided:
        try:
            changes["cron"] = parse(decided["cron"])
        except CronError as exc:
            return job, str(exc)
        changes["declared_cron"] = job.cron.text
    if "timeout" in decided:
        timeout = decided["timeout"]
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
            return job, "timeout is a whole number of seconds, 1 or more."
        changes["timeout"] = timeout
    return replace(job, **changes), None


def build_schedule(declared: dict, overrides=None, commands=None) -> Schedule:
    """Every job of a product.

    ``declared`` maps each feature's package name to its
    [tool.splent.schedule] (None when it has none), ``overrides`` is the
    product's table, and ``commands`` maps a feature's short name to the
    names of its commands (None skips that check).
    """
    jobs: list[Job] = []
    errors: list[str] = []
    for feature, raw in declared.items():
        names = None
        if commands is not None:
            names = commands.get(feature_short(feature), [])
        found, problems = parse_feature_schedule(feature, raw, names)
        jobs.extend(found)
        errors.extend(problems)
    schedule = apply_overrides(jobs, overrides)
    schedule.errors[:0] = errors
    return schedule
