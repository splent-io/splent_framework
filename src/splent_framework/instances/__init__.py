"""A product that is several, each on its own: a course, an edition, a client.

With ``SPLENT_INSTANCES=true`` one installation serves many instances, each
under its name (``/2026``, ``/2027``). An instance is a whole product: its
database, its files, its accounts, its settings, its sessions. None knows of
another, so nothing has to be kept apart by hand and no feature has to know.

    SPLENT_INSTANCE=2026 splent db:upgrade     # any command, over one of them
    python -m splent_framework.instances create 2027 "Course 2027"
    python -m splent_framework.instances list | upgrade

An app is of one instance from the moment it is built: the variable, or
``building(name)``, says of which, and ``settings.py`` moves everything it
keeps. Without one, the app is the front: ``front.py`` gives each request to
the app of its instance, and what names none goes to the current one.

The list of them is a table of the product's own database, ``catalog.py``.
A new one starts empty; ``on_instance_created`` puts in it what it needs.
"""

from splent_framework.instances.catalog import (
    CLOSED,
    FAILED,
    PREPARING,
    READY,
    Catalog,
    Instance,
    InstanceError,
)
from splent_framework.instances.create import (
    create_instance,
    in_each,
    on_instance_created,
)
from splent_framework.instances.settings import (
    building,
    catalog,
    current_instance,
    instance_here,
    instances_on,
)

__all__ = [
    "CLOSED",
    "FAILED",
    "PREPARING",
    "READY",
    "Catalog",
    "Instance",
    "InstanceError",
    "building",
    "catalog",
    "create_instance",
    "current_instance",
    "instance_here",
    "instances_on",
    "in_each",
    "on_instance_created",
]
