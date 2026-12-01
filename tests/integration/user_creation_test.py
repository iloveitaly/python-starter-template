from playwright.sync_api import Page, expect

from app.factories.constants import CLERK_DEV_USER_PASSWORD
from app.generated.react_router_routes import react_router_url

from app.models.user import User

from .clerk import (
    CLERK_USER_BUTTON_SELECTOR,
    clerk_test_email,
    setup_clerk_testing_token,
    submit_clerk_otp,
)
from .utils import login_as_dev_user, wait_for_authenticated_home, wait_for_loading


def test_signin(server, page: Page, assert_snapshot) -> None:
    _user = login_as_dev_user(page)

    expect(page.locator("body")).to_contain_text("Hello From Internal Python")

    assert_snapshot(page)

    assert User.count() == 1


def test_signup(server, page: Page, assert_snapshot) -> None:
    # paranoid testing to ensure database cleaning is working
    assert User.count() == 0

    setup_clerk_testing_token(page)

    test_email = clerk_test_email()

    page.goto(react_router_url("/"))

    page.get_by_text("Sign up").click()

    page.get_by_label("Email address").click()
    page.get_by_label("Email address").fill(test_email)
    page.get_by_label("Password", exact=True).fill(CLERK_DEV_USER_PASSWORD)
    page.get_by_role("button", name="Continue", exact=True).click()

    submit_clerk_otp(page)
    wait_for_authenticated_home(page)

    expect(page.locator("body")).to_contain_text("Hello From Internal Python")

    assert_snapshot(page)

    wait_for_loading(page)

    assert_snapshot(page)

    # user should be created at this point!
    assert User.count() == 1

    # logout — Clerk UserButton popover actions are buttons, not menuitems
    page.locator(f"{CLERK_USER_BUTTON_SELECTOR} button").click()
    page.get_by_role("button", name="Sign out").click()

    expect(page.locator("body")).to_contain_text("Sign in")

    assert_snapshot(page)
