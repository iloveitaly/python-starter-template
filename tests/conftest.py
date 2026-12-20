import pprint
import sys

import detect_shadowed_modules
import pytest
from tests.raw_utils import banner, autoload_pytest_plugins_list

# must be registered before the module is first imported
pytest.register_assert_rewrite("tests.integration.utils")

# shadowed modules have been the cause of many lost hours, I prefer to be obnoxious about notifying myself about them
if shadowed_modules := detect_shadowed_modules.find_conflicts():
    banner(
        "Shadowed modules detected! This can lead to unexpected behavior!\n\n"
        f"{pprint.pformat(shadowed_modules)}",
        color="yellow",
    )

import os

# When running locally, switching to the full-blown CI environment is a pain.
# To make it quick & easy to run tests, we force the environment to test and load cached CI environment variables (if we can).
# This will not be the same as CI, but it's closer and faster for devprod. It should never run on CI!
if os.getenv("PYTHON_ENV", "development") != "test":
    banner(
        "PYTHON_ENV is not set to 'test', forcing.\n\n"
        "Additional variables may be set in 'env/test.sh' and required to run tests.\n\n"
        "Consider using `just py_test`",
    )

    os.environ["PYTHON_ENV"] = "test"

    assert "app" not in sys.modules, (
        "app modules should not be imported before environment is set"
    )

    from tests.direnv import load_ci_environment

    load_ci_environment()

import multiprocessing
from pathlib import Path
import stripe

import pytest
from activemodel.pytest import database_reset_transaction, database_reset_truncate
from activemodel.session_manager import get_engine
from dbos import DBOS
from pytest import Config, FixtureRequest
from whenever import SYSTEM_TZ, ZonedDateTime

from app.env import env, loose_env

# important to ensure model metadata is added to the application
import app.models  # noqa: F401
from app.configuration.database import database_url
from app.configuration.jobs import (
    DBOS_SYSTEM_SCHEMA,
    DEFAULT_JOB_QUEUE_NAME,
    init_dbos,
    job_schedules,
)
from app.configuration.lang import process_locale
from app.configuration.redis import get_redis
from app.environments import is_local_testing, is_wsl

from .constants import PLAYWRIGHT_CHROME_WS_ENDPOINT, TEST_RESULTS_DIRECTORY
from .integration.server import assert_playwright_server_version
from .log import log

# add any local plugins here, ex: ["tests.plugins.improved_playwright_failures"]
pytest_plugins = autoload_pytest_plugins_list("plugins")

log.info("multiprocess start method", start_method=multiprocessing.get_start_method())


# NOTE this runs on any pytest invocation, even if no tests are run
def pytest_configure(config: Config):
    """
    # Why pytest_configure vs toml/ini

    Defining global configuration like `playwright_console_ignore` here in `conftest.py`
    instead of `pyproject.toml` is technically a Pytest anti-pattern because it mutates
    the config object after parsing, which breaks CLI overrides and `pytest --showconfig`.

    However, we are intentionally doing this to:

    1. Keep application-specific test logic closer to the test code.
    2. Allow static analysis and linting of this configuration.
    3. Prevent `pyproject.toml` from getting cluttered with app-specific regex strings.

    To mitigate the CLI breakage, you can *append* to an existing option rather than
    blindly overwriting them.
    """

    # TODO huh, maybe we should use anyio instead?
    # TODO pretty sure this doesn't actually work to disable plugins
    # anyio is installed by some other packages and it's plugin is discovered automatically, we disable it in favor of asyncio
    config.option.plugins = ["no:anyio"]

    # when configuring in code, a tuple is used for the (mod, class) reference
    # check out _pytest/debugging.py for implementation details
    config.option.usepdb_cls = ("pdbr", "RichPdb")

    config.option.disable_warnings = True

    # this forces beautiful-traceback to be used instead of the default pytest tb, which is absolutely terrible
    config.option.tbstyle = "native"

    # playwright config
    config.option.screenshot = "only-on-failure"
    config.option.tracing = "retain-on-failure"
    # TODO although output is a generic-sounding CLI option, it's specific to playwright
    config.option.output = env.str("PLAYWRIGHT_RESULT_DIRECTORY")

    # must be session to align with playwright expectations
    config.option.asyncio_mode = "auto"
    # TODO right now this option can only be set on ini, which is strange
    # config.option.asyncio_default_fixture_loop_scope = "session"

    # without this, if the test succeeds, no output is provided
    # this is a good default, but makes it much harder to debug what is going on
    config.option.log_cli = True
    # config.option.log_cli_level = "INFO"

    # lower debug level for file debugging, so we can download this artifact and view detailed debugging
    config.option.log_file = str(TEST_RESULTS_DIRECTORY / "pytest.log")
    # config.option.log_file_level = "DEBUG"

    config.option.enable_beautiful_traceback = True

    # simplify pytest tracebacks by hiding useless internal pytest-y frames
    config.option.beautiful_traceback_exclude_patterns = [
        "^_pytest/",
        "^pluggy/",
        "^playwright/",
        "^sentry_sdk/",
    ]

    # https://github.com/iloveitaly/pytest-playwright-visual-snapshot
    # disable visual assertions when running locally, unless updating snapshots
    config.option.playwright_visual_disable_snapshots = (
        is_local_testing() and not config.option.playwright_visual_update_snapshots
    )
    config.option.playwright_visual_matcher = "odiff"
    # odiff `diffPercentage` is a percent of the image (0-100), not a 0-1 fraction.
    config.option.playwright_visual_assertion_kwargs = {
        "antialiasing": True,
        "pixel_percentage_threshold": 0.01,
    }

    config.option.playwright_visual_snapshots_path = env.path(
        "PLAYWRIGHT_VISUAL_SNAPSHOT_DIRECTORY"
    )
    config.option.playwright_visual_snapshot_failures_path = (
        TEST_RESULTS_DIRECTORY / "playwright_visual_snapshot_failures"
    )
    # Nested pytest_configure runs first; Clerk masks must be set here or they
    # are overwritten.
    config.option.playwright_visual_snapshot_masks = [
        # UserButton avatar pixels change between runs
        '[data-clerk-component="UserButton"]',
    ]

    config.option.playwright_console_ignore = [
        # ignore console errors from third-party services using dummy dev keys
        {"domain": "googletagmanager.com"},
        {"domain": "posthog.com"},
        {"domain": "sentry.io"},
    ]

    if not config.option.playwright_artifacts_output:
        config.option.playwright_artifacts_output = TEST_RESULTS_DIRECTORY / "playwright-artifacts"
    else:
        # TODO remove print in the future, still trying to understand exactly when/how these options are set
        print("playwright artifacts output directory:", config.option.playwright_artifacts_output)

    config.option.activemodel_preserve_tables = [
        "alembic_version",
        # add any tables you want to preserve here
    ]


def pytest_sessionstart(session):
    "only executes once if a test is run, at the beginning of the test suite execution"
    from .utils import delete_all_clerk_users

    # without this, the clerk dev instance will get cluttered and throw errors
    delete_all_clerk_users()

    # clear out any previous cruft in this DB, which is why...
    database_reset_truncate(pytest_config=session.config)


def _reset_dbos_database() -> None:
    "Reset DBOS system tables using DBOS's built-in truncator after closing pooled app connections"

    # DBOS.reset_system_database(truncate=True) runs pg_terminate_backend on other connections to the shared test DB,
    # so dispose ActiveModel's pool first to avoid leaving dead sockets in the pool
    get_engine().dispose()
    DBOS.reset_system_database(
        system_database_url=database_url(),
        schema=DBOS_SYSTEM_SCHEMA,
        truncate=True,
    )


@pytest.fixture
def dbos_reset():
    "Ensure no in-process DBOS runtime is active and reset the DBOS system schema before and after a test"

    DBOS.destroy(workflow_completion_timeout_sec=0)
    _reset_dbos_database()
    try:
        yield
    finally:
        DBOS.destroy(workflow_completion_timeout_sec=0)
        _reset_dbos_database()


@pytest.fixture
def dbos_runtime(dbos_reset):
    "Start an isolated DBOS runtime with queues and schedules for job tests"

    init_dbos()
    DBOS.register_queue(DEFAULT_JOB_QUEUE_NAME, polling_interval_sec=0.05)
    DBOS.apply_schedules(job_schedules())
    yield


@pytest.fixture
def sync_jobs(dbos_runtime, monkeypatch):
    """
    Run DBOS enqueued jobs synchronously during a test while still executing real DBOS workflows.

    Replaces `DBOS.enqueue_workflow` with `DBOS.start_workflow` + `handle.get_result()`, avoiding
    queue polling delays so enqueued jobs are already complete when `.queue()` returns.
    """

    def _run_sync(_queue_name, func, *args, **kwargs):
        handle = DBOS.start_workflow(func, *args, **kwargs)
        handle.get_result()
        return handle

    monkeypatch.setattr(DBOS, "enqueue_workflow", staticmethod(_run_sync))


@pytest.fixture(scope="function", autouse=True)
def clear_redis():
    "clear the redis database completely before each test"
    get_redis().flushdb()
    yield


# TODO we should really throw an exception if integration and non-integration tests are mixed, this will cause DB related issues
def is_integration_test(request: FixtureRequest):
    integration_tests = Path(__file__).parent / "integration"

    # should never occur!
    if not integration_tests.exists():
        raise FileNotFoundError(
            f"Integration tests directory does not exist: {integration_tests}"
        )

    current_test_path = request.node.path

    # is the current test within the integration tests directory?
    if str(current_test_path).startswith(str(integration_tests)):
        return True

    return False


@pytest.fixture(scope="function", autouse=True)
def datatabase_reset_transaction_for_standard_tests(request):
    """
    Use a single entrypoint to determine what database reset strategy to use. It's important that transaction and truncation
    are not mixed, I saw very odd DB related errors when this happened.
    """

    uses_dbos = (
        "dbos_runtime" in request.fixturenames or "dbos_reset" in request.fixturenames
    )
    if is_integration_test(request) or uses_dbos:
        # transaction rollback cannot be used with integration tests or DBOS background threads since they use
        # separate DB connections and cannot see uncommitted rows from the test transaction
        database_reset_truncate(pytest_config=request.config)
        try:
            yield
        finally:
            if uses_dbos:
                database_reset_truncate(pytest_config=request.config)
        return

    yield from database_reset_transaction()


@pytest.fixture
def stripe_client():
    return stripe.StripeClient(env.str("STRIPE_SECRET_KEY"))


@pytest.fixture
def httpx2_breakpoint(httpx2_mock):
    """
    Debug fixture for httpx2-pytest that pauses at every HTTP request interception.

    Usage:
        def test_something(httpx2_breakpoint):
            # Your test code here
            # When httpx2 makes a request, you'll hit a breakpoint
            # and can inspect the request object

    Based on: https://til.simonwillison.net/pytest/pytest-httpx-debug
    """
    return httpx2_mock


def pytest_collection_modifyitems(items):
    for item in items:
        if "httpx2_breakpoint" not in item.fixturenames:
            continue

        item.add_marker(
            pytest.mark.httpx2_mock(should_mock=_open_httpx2_breakpoint),
            append=False,
        )


def _open_httpx2_breakpoint(request):
    import json

    print("\nHTTPX2 Request Intercepted:")
    print(f"URL: {request.url}")

    if request.content:
        try:
            print("Body:")
            pprint.pprint(json.loads(request.content))
        except (json.JSONDecodeError, TypeError):
            print(f"Body (raw): {request.content}")

    print(f"Method: {request.method}")
    print(f"Headers: {dict(request.headers)}")

    breakpoint()
    return True


def should_use_docker_chrome(config: pytest.Config) -> bool:
    """
    Attach Playwright to the compose chromium over its websocket endpoint.

    CI always does. Locally, `--headed` and `PWDEBUG` need a host window, and
    docker chrome is used only when `PLAYWRIGHT_CHROME_WS_ENDPOINT` is set.
    """
    if not is_local_testing():
        return True

    if config.getoption("--headed"):
        return False

    # PWDEBUG opens the inspector against a local browser window
    if loose_env.str("PWDEBUG") in {"1", "console"}:
        return False

    return bool(PLAYWRIGHT_CHROME_WS_ENDPOINT)


@pytest.fixture(scope="session")
def connect_options(pytestconfig: pytest.Config):
    if not should_use_docker_chrome(pytestconfig):
        return None

    assert PLAYWRIGHT_CHROME_WS_ENDPOINT, (
        "PLAYWRIGHT_CHROME_WS_ENDPOINT must be set when using docker chrome"
    )
    log.info("using docker chromium", endpoint=PLAYWRIGHT_CHROME_WS_ENDPOINT)

    assert_playwright_server_version(PLAYWRIGHT_CHROME_WS_ENDPOINT)

    return {"endpoint": PLAYWRIGHT_CHROME_WS_ENDPOINT}


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args, pytestconfig: pytest.Config):
    args = list(browser_type_launch_args.get("args", []))

    # prevent scrollbars from causing responsive width jumps in visual snapshots
    args.append("--hide-scrollbars")

    # auto-disable GPU if we detect we are inside WSL
    # as GPU acceleration in WSL can be unstable and cause test failures,
    # we disable it for better stability
    if is_wsl() and not should_use_docker_chrome(pytestconfig):
        log.info("wsl detected: disabling gpu for stability")
        args.append("--disable-gpu")

    launch_options = {**browser_type_launch_args, "args": args}

    if not should_use_docker_chrome(pytestconfig):
        return launch_options

    # the container has no display, even if a desktop debugger is attached
    launch_options["headless"] = True
    return launch_options


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args, pytestconfig: pytest.Config):
    """
    Pin the process locale and timezone on compose-chromium contexts.

    pytest builds this once per session, the first time a test requests
    `page`, `context`, or `new_context`. pytest-playwright then passes the
    dict to `browser.new_context()` for each of those tests. The locale comes
    from `process_locale()`. The timezone id comes from `whenever`'s
    `SYSTEM_TZ`, which `env/all.sh` sets to UTC. Without docker chrome, the
    plugin's own args are returned unchanged.
    """
    if not should_use_docker_chrome(pytestconfig):
        return browser_context_args

    return {
        **browser_context_args,
        "locale": process_locale(),
        "timezone_id": ZonedDateTime.now(SYSTEM_TZ).tz_id,
    }
