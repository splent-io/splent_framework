"""python -m splent_framework.instances list | create | prepare
| current | close | reopen"""

import json
import sys

from splent_framework.instances import create
from splent_framework.instances.catalog import InstanceError
from splent_framework.instances.settings import EXTENSION, catalog


def main(argv: list[str]) -> int:
    what, *rest = argv or ["list"]
    app = create.front_app()
    if EXTENSION not in app.extensions:
        raise InstanceError("This product has no instances (SPLENT_INSTANCES).")
    known = catalog(app)
    if what == "list":
        for one in known.all():
            star = "*" if one.current else " "
            print(star, one.name, one.state, one.title, one.problem or "", sep="\t")
    elif what == "create" and len(rest) == 2:
        known.add(*rest)
        create.prepare(app, rest[0], {})
        print(f"{rest[0]} is ready")
    elif what == "prepare" and len(rest) == 1:
        create.prepare(app, rest[0], json.loads(sys.stdin.read() or "{}"))
    elif what in ("current", "close", "reopen") and len(rest) == 1:
        {
            "current": known.make_current,
            "close": known.close,
            "reopen": known.reopen,
        }[what](rest[0])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except InstanceError as error:
        print(error, file=sys.stderr)
        sys.exit(1)
