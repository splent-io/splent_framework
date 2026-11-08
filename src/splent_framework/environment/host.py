import os
from splent_framework.utils.workspace_env import load_workspace_env

load_workspace_env()


# Where the application listens, per test type and WORKING_DIR. Inside a SPLENT
# container (WORKING_DIR=/workspace) locust and the e2e tests run in the
# product's web container, next to the dev server on port 5000. Keys are
# compared without a trailing slash, so "/workspace" and "/workspace/" match.
HOST_MAPPING = {
    "locust": {
        "": "http://localhost:5000",
        "/workspace": "http://localhost:5000",
        "/vagrant": "http://localhost:5000",
    },
    "selenium": {
        "": "http://localhost:5000",
        "/workspace": "http://localhost:5000",
        "/vagrant": "http://localhost:5000",
    },
}

# Each test type can be pointed somewhere else explicitly.
OVERRIDE_VARS = {
    "locust": "LOCUST_TARGET_URL",
    "selenium": "SELENIUM_TARGET_URL",
}


def get_host_for_testing(test_type: str) -> str:
    """
    Get the host URL for testing based on the test type and the working directory.

    Parameters:
    test_type (str): The type of test (either "locust" or "selenium").

    Returns:
    str: The host URL corresponding to the test type and working directory.

    Raises:
    ValueError: If the test type is unknown or the WORKING_DIR value is not mapped.
    """
    if test_type not in HOST_MAPPING:
        raise ValueError(f"Unknown test type: {test_type}")

    raw = os.getenv("WORKING_DIR", "")
    working_dir = raw.rstrip("/")
    mapping = HOST_MAPPING[test_type]
    if working_dir in mapping:
        return mapping[working_dir]

    known = ", ".join(repr(k) for k in mapping)
    raise ValueError(
        f"Cannot pick a {test_type} host for WORKING_DIR={raw!r}. Known values "
        f"are {known} (a trailing slash is ignored). Set "
        f"{OVERRIDE_VARS[test_type]} to the application's base URL, for example "
        "http://localhost:5000, or set WORKING_DIR=/workspace inside a SPLENT "
        "container."
    )


def get_host_for_locust_testing() -> str:
    """
    Get the host URL for locust testing.

    ``LOCUST_TARGET_URL`` wins when set, for an application that is not
    listening on the default port next to Locust.

    Returns:
    str: The host URL for locust testing.
    """
    override = os.getenv(OVERRIDE_VARS["locust"])
    if override:
        return override
    return get_host_for_testing("locust")


def get_host_for_selenium_testing() -> str:
    """
    Get the host URL for selenium testing.

    ``SELENIUM_TARGET_URL`` wins when set. It is needed whenever the browser
    runs somewhere other than the machine running the tests, typically a
    selenium grid node: the URL is resolved by the browser, so the default
    ``localhost`` would point the browser at itself instead of at the
    application. Set it to a host the browser container can reach, such as the
    web or proxy container name.

    Returns:
    str: The host URL for selenium testing.
    """
    override = os.getenv(OVERRIDE_VARS["selenium"])
    if override:
        return override
    return get_host_for_testing("selenium")
