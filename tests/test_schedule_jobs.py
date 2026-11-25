"""The jobs features declare, and what a product decides about them
(schedule/jobs.py)."""

from splent_framework.schedule.jobs import (
    DEFAULT_TIMEOUT,
    build_schedule,
    parse_feature_schedule,
)

NOTES = {
    "purge": {
        "command": "purge --older-than 90",
        "cron": "30 4 * * *",
        "timeout": 600,
        "help": "Delete old notes.",
    },
    "digest": {"command": "digest", "cron": "0 8 * * mon"},
}


def test_a_declared_job_runs_one_of_the_features_commands():
    jobs, errors = parse_feature_schedule(
        "splent_feature_notes", NOTES, ["purge", "digest"]
    )

    assert errors == []
    purge, digest = jobs
    assert purge.id == "notes.purge"
    assert purge.argv() == ["feature:notes", "purge", "--older-than", "90"]
    assert purge.timeout == 600
    assert digest.timeout == DEFAULT_TIMEOUT


def test_a_command_the_feature_does_not_have_is_refused():
    _, errors = parse_feature_schedule(
        "splent_feature_notes",
        {"x": {"command": "vacuum", "cron": "@daily"}},
        ["purge"],
    )

    assert errors == [
        "splent_feature_notes: job 'x' runs 'vacuum', which is not one of the "
        "feature's commands (purge)."
    ]


def test_every_entry_that_cannot_be_used_is_named():
    raw = {
        "Bad Name": {"command": "purge", "cron": "@daily"},
        "no-cron": {"command": "purge"},
        "bad-cron": {"command": "purge", "cron": "61 * * * *"},
        "extra": {"command": "purge", "cron": "@daily", "every": 3},
        "zero": {"command": "purge", "cron": "@daily", "timeout": 0},
        "fine": {"command": "purge", "cron": "@daily"},
    }

    jobs, errors = parse_feature_schedule("splent_feature_notes", raw, ["purge"])

    assert [job.name for job in jobs] == ["fine"]
    assert len(errors) == 5
    assert all(error.startswith("splent_feature_notes: job") for error in errors)


def test_the_product_moves_a_job_turns_one_off_and_changes_a_timeout():
    schedule = build_schedule(
        {"splent_feature_notes": NOTES},
        {
            "notes.purge": {"cron": "0 5 * * 0", "timeout": 1200},
            "notes.digest": "off",
        },
        {"notes": ["purge", "digest"]},
    )

    assert schedule.errors == []
    (purge,) = schedule.jobs
    assert purge.cron.text == "0 5 * * 0"
    assert purge.declared_cron == "30 4 * * *"
    assert purge.timeout == 1200
    assert [job.id for job in schedule.off] == ["notes.digest"]


def test_a_product_that_names_no_job_or_writes_a_bad_time_is_told():
    schedule = build_schedule(
        {"splent_feature_notes": NOTES},
        {"notes.vacuum": "off", "notes.purge": "every day"},
        {"notes": ["purge", "digest"]},
    )

    assert any(
        "'notes.vacuum', which no feature declares" in e for e in schedule.errors
    )
    assert any("'notes.purge'" in e for e in schedule.errors)
    # A bad decision keeps the feature's time rather than losing the job.
    assert {job.id for job in schedule.jobs} == {"notes.purge", "notes.digest"}


def test_a_feature_without_the_table_declares_nothing():
    schedule = build_schedule({"splent_feature_notes": None}, None, {})

    assert schedule.jobs == [] and schedule.errors == []
