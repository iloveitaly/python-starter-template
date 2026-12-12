"""
Regenerate the XML sitemap in the static public directory on a schedule.
"""

from app.celery import celery_app
from app.commands import generate_sitemap


def perform() -> None:
    """
    Regenerate sitemap.xml from current React Router routes.
    """

    generate_sitemap.perform()


perform_celery = celery_app.task(perform)


def queue():
    "always use this method to queue jobs so it's easy to swap out the job system"
    return perform_celery.delay()
