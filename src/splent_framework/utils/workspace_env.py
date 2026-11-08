"""The workspace .env, found from WORKING_DIR.

A bare ``load_dotenv()`` looks for a .env next to the module that calls it
and then in every folder above. In the CLI's container the framework and the
CLI live under /workspace, so that search always ended in /workspace/.env,
whatever WORKING_DIR the command was given. A workspace somewhere else then
ran with the SPLENT_APP and credentials of /workspace, and commands meant for
it changed the product selected there.

When WORKING_DIR is set, the workspace .env is the one in that folder, or
none. Without WORKING_DIR the search works as before.
"""

import os

from dotenv import find_dotenv, load_dotenv


def workspace_env_file() -> str:
    """The path of the workspace .env, or "" when there is none."""
    working_dir = os.getenv("WORKING_DIR")
    if working_dir:
        path = os.path.join(working_dir, ".env")
        return path if os.path.isfile(path) else ""
    return find_dotenv()


def load_workspace_env() -> str:
    """Load the workspace .env without replacing what is already set.

    Returns the file read, or "" when there was none.
    """
    path = workspace_env_file()
    if path:
        load_dotenv(path)
    return path
