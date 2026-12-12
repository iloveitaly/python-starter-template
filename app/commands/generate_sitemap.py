"""
Generate the XML sitemap from typed React Router routes.
"""

from pathlib import Path

from app import root
from app.constants import BASE_URL, JAVASCRIPT_CLIENT_BUILD_DIR
from app.generated.react_router_routes import SitemapConfig

SITEMAP_FILENAME = "sitemap.xml"

sitemap = SitemapConfig(
    base_url=BASE_URL,
    output=root / JAVASCRIPT_CLIENT_BUILD_DIR / SITEMAP_FILENAME,
    exclude=["/home", "/form", "/logout"],
    default_changefreq="weekly",
)


def perform() -> Path:
    return sitemap.generate()
