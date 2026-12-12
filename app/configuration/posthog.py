import posthog

from app.env import env
from app.environments import is_debug_logging, is_production


# TODO we should have an automated test for this, probably using an integration test, where posthog is NOT disabled
def posthog_error_handler(error, batch):
    from app import log

    log.warning("posthog error", error=error, batch=batch)


POSTHOG_SECRET_KEY = env.str("POSTHOG_SECRET_KEY")
POSTHOG_HOST = env.str("POSTHOG_HOST", "https://us.i.posthog.com")

posthog_client = posthog.Posthog(
    project_api_key=POSTHOG_SECRET_KEY,
    host=POSTHOG_HOST,
    # don't use Sentry *and* posthog for error tracking!
    enable_exception_autocapture=False,
    # there is no builtin fastapi integration for exceptions!
    on_error=posthog_error_handler,
)

if not is_production():
    posthog_client.disabled = True

# Module-level APIs (`posthog.new_context`, `posthog.capture`, …) use this client.
# Without it, contexts fall back to a separately constructed default instance.
posthog.default_client = posthog_client


def configure_posthog():
    pass


if is_debug_logging():
    # posthog/__init__.py uses a PEP 484 type comment (`debug = False  # type: bool`) that ty ignores, inferring Literal[False]
    posthog.debug = True  # ty: ignore[invalid-assignment]

# A/B test
# variant = posthog.get_feature_flag("experiment-feature-flag-key", "user_distinct_id")
# TODO implement local evaluation https://posthog.com/docs/feature-flags/local-evaluation
