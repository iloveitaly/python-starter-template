"""
This is an attempt to fix a very specific problem: some tests require CI-specific environment variables.
In order to load them, and keep the state consistent across local testing and CI, we use direnv.

However, it's easier to just run `pytest` and never think about environment variables.

- This logic should only be run *locally* when running tests
- The application should NOT be started before this is run, otherwise it won't work properly
- This means, this file should be very careful about imports: keep this file self-contained as much as possible and DO NOT
  import any code which imports `app` in this file.
"""

import hashlib
import json
import os
import shutil
import subprocess  # nosec B404
import sys
import typing as t
from pathlib import Path

from .constants import TMP_DIRECTORY
from .log import log

DIRENV_STATE_DIRECTORY = TMP_DIRECTORY / "direnv_state"


def is_using_direnv() -> bool:
    """
    We can't assume all developers will be using direnv locally, so let's check for the presence of
    direnv-related variables in their environment.
    """

    return "DIRENV_FILE" in os.environ


def run_just_recipe(recipe: str, **kwargs) -> str:
    """
    Run a just recipe, should be used sparingly, but useful in getting the project state into the correct spot and
    connecting to the javascript frontend build process.
    """
    if not shutil.which("just"):
        raise FileNotFoundError(
            "just executable not found in PATH. Ensure just is installed and in PATH/setup is correct."
        )

    # just is resolved from PATH above and the recipe is not a shell string
    result = subprocess.run(  # nosec B603, B607
        ["just", recipe],
        check=True,
        capture_output=True,
        text=True,
        **kwargs,
    )

    assert isinstance(result.stdout, str)
    return result.stdout


def direnv_ci_environment() -> dict[str, t.Any]:
    # NOTE very important command! This should filter PATH, and some other stuff
    raw_result = run_just_recipe("direnv_export_ci", timeout=30)

    if not raw_result.strip():
        raise ValueError("Empty output from direnv export json command")

    json_result = json.loads(raw_result)

    return json_result


def direnv_state_sha() -> str:
    # glob all .env* files and hash their modified times
    env_files = sorted(
        [Path(".envrc")] + list(Path("env").glob("*")),
        key=str,
    )

    # make sure more than one file is found (envrc is assumed!)
    if len(env_files) <= 1:
        raise ValueError("No env files found")

    mtimes = "".join(str(f.stat().st_mtime) for f in env_files)
    sha = hashlib.sha256(mtimes.encode()).hexdigest()

    log.info(
        "env files inspected for direnv state", env_files=[str(f) for f in env_files]
    )

    return sha


def update_environment(env: dict[str, t.Any]) -> None:
    """
    Update the python environment in-place with the given env dict.

    Warning: This function has side effects on the current process and any subprocesses.
    Changes to environment variables like PATH, PYTHONPATH, PYTHONHOME can affect
    command resolution, module imports, and interpreter behavior.

    Args:
        env: Dictionary of environment variables to set
    """

    dangerous_keys = ["PATH", "PYTHONPATH", "PYTHONHOME"]

    for key in dangerous_keys:
        if key in env:
            raise ValueError(
                f"Attempting to modify dangerous environment variable: {key}"
            )

    log.debug("updating environment variables", env_vars=list(env.keys()))

    # IMPORTANT this line is critical: if the env is not updated properly, it will NOT propagate to subprocesses
    # like the integration test server.
    os.environ.update(env)


def load_ci_environment():
    if not is_using_direnv():
        log.info("skipping direnv setup, not using direnv locally")
        return

    assert "app" not in sys.modules, (
        "app not be imported before environment is set. "
        "this is probably caused a recently-created import in conftest.py or tests/direnv.py that should be reordered."
    )

    sha = direnv_state_sha()

    DIRENV_STATE_DIRECTORY.mkdir(parents=True, exist_ok=True)

    direnv_state_file = DIRENV_STATE_DIRECTORY / sha

    # if state file exists, then load the cached env state
    if direnv_state_file.exists():
        ci_environment = json.loads(direnv_state_file.read_text())
        update_environment(ci_environment)
        log.info(
            "direnv environment loaded from cache", direnv_state_file=direnv_state_file
        )

        return

    # if it doesn't exist, let's load the env state and write it to the file
    ci_environment = direnv_ci_environment()

    # compare the generated CI env with the current environment and only include the delta in our state file
    filtered_ci_environment = {
        k: v for k, v in ci_environment.items() if os.environ.get(k) != v
    }
    direnv_state_file.write_text(json.dumps(filtered_ci_environment))
    update_environment(filtered_ci_environment)

    log.info(
        "direnv environment loaded and cached", direnv_state_file=direnv_state_file
    )
