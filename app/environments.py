import functools
import logging
import platform
import sys
from enum import StrEnum

from app.env import env, loose_env


class PythonEnvironment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"
    STAGING = "staging"
    PREVIEW = "preview"


def is_macos():
    "macos is only for development"

    return sys.platform == "darwin"


def is_linux_for_development():
    """
    This is not perfect and assumes you are using a Linux box with Wayland for development.
    """
    return (
        sys.platform == "linux"
        and not is_github_actions()
        and loose_env.str("WAYLAND_DISPLAY")
    )


def python_environment() -> PythonEnvironment:
    return PythonEnvironment(env.str("PYTHON_ENV", "development").lower())


def assert_environment() -> PythonEnvironment:
    """Raise if PYTHON_ENV is missing or not a known environment."""
    return PythonEnvironment(env.str("PYTHON_ENV").lower())


def is_testing() -> bool:
    return python_environment() is PythonEnvironment.TEST


def is_github_actions():
    return env.bool("GITHUB_ACTIONS", False)


def is_local_testing():
    """
    Are tests being run outside of a CI environment?

    For determining when to auto-build javascript assets when running integration tests locally
    """

    return is_testing() and (
        # a user or script could set CI=true locally, but we'll never be running in CI on macos
        env.bool("CI", False) is False
        or is_macos()
        or is_wsl()
        or is_linux_for_development()
    )


def is_integration_testing():
    """
    Are we running integration tests?

    Integration tests spawn a separate python process to run the fastapi server alongside the
    pytest instance and playwright process.

    This is helpful for enabling additional integrations which you don't want enabled during
    unit tests or local development. For instance, Posthog integration.
    """
    return is_testing() and env.bool("PYTEST_INTEGRATION_TESTING", False)


def is_debug_logging():
    """
    Are we debug level or lower?

    Useful for automatically enabling debug mode in various external libraries
    """

    # effective level will return the level of the logger, taking into account the parent loggers
    return logging.getLogger().getEffectiveLevel() <= logging.DEBUG


def is_production() -> bool:
    return python_environment() is PythonEnvironment.PRODUCTION


def is_staging() -> bool:
    return python_environment() is PythonEnvironment.STAGING


def is_preview() -> bool:
    """
    Preview environments are distinct from staging in that they are throwaway environments tied to a single PR
    """

    return python_environment() is PythonEnvironment.PREVIEW


def is_productionish() -> bool:
    """
    Is this environment production-like, meaning production, staging, or preview
    """

    return is_production() or is_staging() or is_preview()


def is_development() -> bool:
    return python_environment() is PythonEnvironment.DEVELOPMENT


def is_pytest():
    """
    PYTEST_CURRENT_TEST is set by pytest to indicate the current test being run
    """
    return loose_env.str("PYTEST_CURRENT_TEST") is not None


def is_alembic_migration():
    """
    Returns True if the code is running inside an active Alembic migration process.
    """

    return env.bool("ALEMBIC_MIGRATION", False)


DEFAULT_APPLICATION_NAME = "python-app"

# checked in priority order: standard OpenTelemetry override first, then platform-injected service/app names
# note: Dokku does not inject an app name into runtime containers by default (only DYNO), so set OTEL_SERVICE_NAME on Dokku if needed
APPLICATION_NAME_ENV_VARS = (
    # official OpenTelemetry SDK standard (https://opentelemetry.io/docs/specs/otel/configuration/sdk-environment-variables/)
    "OTEL_SERVICE_NAME",
    "RAILWAY_SERVICE_NAME",
    "RAILWAY_PROJECT_NAME",
    "DOKKU_APP_NAME",
    "FLY_APP_NAME",
    "RENDER_SERVICE_NAME",
    "HEROKU_APP_NAME",
)


@functools.cache
def application_name() -> str:
    """
    Infer the service/application name from standard hosting platform env vars, falling back to a generic name.
    """

    for env_var in APPLICATION_NAME_ENV_VARS:
        value = loose_env.str(env_var)
        if value and (stripped := str(value).strip()):
            return stripped

    return DEFAULT_APPLICATION_NAME


def is_wsl():
    """
    wsl platform is reported as linux, so we need to check for the presence of WSL specific environment variables
    """
    return "microsoft" in platform.uname().release.lower()
