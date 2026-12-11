import logging

from clerk_backend_api import Clerk

from app.env import env
from app.environments import is_debug_logging

CLERK_PRIVATE_KEY = env.str("CLERK_PRIVATE_KEY")

debug_logger = logging.getLogger("app.clerk") if is_debug_logging() else None

clerk = Clerk(
    bearer_auth=CLERK_PRIVATE_KEY,
    timeout_ms=5_000,
    debug_logger=debug_logger,
)
