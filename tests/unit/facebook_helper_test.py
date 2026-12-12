import hashlib
import sys
from typing import Any

import pytest
from facebook_business.adobjects.serverside.event import Event
from fastapi import BackgroundTasks, Request

from app.generated.react_router_routes import react_router_path

# resolve_fbc ignores the path; a generated route keeps it on the router
REQUEST_PATH = react_router_path("/home")

# all sends are mocked; credentials are only needed to import the helper
with pytest.MonkeyPatch.context() as credentials:
    credentials.setenv("META_PIXEL_ID", "test-pixel")
    credentials.setenv("META_PIXEL_KEY", "test-key")
    import app.helpers.facebook as fb


def make_request(
    *,
    path: str = "/screening",
    query_string: str = "",
    user_agent: str = "pytest-agent",
    cookies: str | None = None,
    host: str = "example.com",
) -> Request:
    headers: list[tuple[bytes, bytes]] = [
        (b"user-agent", user_agent.encode()),
        (b"host", host.encode()),
    ]
    if cookies:
        headers.append((b"cookie", cookies.encode()))

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "server": ("example.com", 443),
        "client": ("203.0.113.10", 5150),
        "path": path,
        "raw_path": path.encode(),
        "query_string": query_string.encode(),
        "headers": headers,
    }

    return Request(scope)


class FakeEventRequest:
    def __init__(
        self,
        sent: list[dict[str, Any]],
        error: RuntimeError | None,
        *,
        pixel_id: str,
        events: list[Event],
        test_event_code: str | None = None,
    ):
        self.sent = sent
        self.error = error
        self.pixel_id = pixel_id
        self.events = events
        self.test_event_code = test_event_code

    def execute(self):
        if self.error:
            raise self.error

        payload: dict[str, Any] = {"data": [event.normalize() for event in self.events]}
        if self.test_event_code:
            payload["test_event_code"] = self.test_event_code
        self.sent.append(payload)


def setup_facebook_mocks(monkeypatch, *, error: RuntimeError | None = None):
    # avoid real SDK init
    class _NoopApi:
        @staticmethod
        def init(**_kwargs):
            return None

    monkeypatch.setattr(fb, "FacebookAdsApi", _NoopApi)

    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        fb,
        "EventRequest",
        lambda **kwargs: FakeEventRequest(sent, error, **kwargs),
    )

    return sent


@pytest.mark.parametrize(
    "user_agent",
    [
        "Uptime-Kuma/2.5.5",
        # Mozilla-compatible, so a "looks like a browser" check would miss it
        "Mozilla/5.0 (compatible; UptimeRobot/2.0; http://www.uptimerobot.com/)",
        "Pingdom.com_bot_version_1.4_(http://www.pingdom.com/)",
        "ELB-HealthChecker/2.0",
        "Amazon-Route53-Health-Check-Service",
        "SentryUptimeBot/1.0 (+https://docs.sentry.io/product/alerts/uptime-monitoring/)",
        "Better Stack Better Uptime Bot Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Cloudflare-Healthchecks",
        # looks like Chrome, and still has to be dropped
        "Mozilla/5.0 (Linux; Android 6.0.1; Nexus 5X Build/MMB29P) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.139 Mobile Safari/537.36 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "Mozilla/5.0 (compatible; AdsBot-Google; +http://www.google.com/adsbot.html)",
        "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
        "Mozilla/5.0 (compatible; AhrefsBot/7.0; +http://ahrefs.com/robot/)",
        "facebookexternalhit/1.1",
        "Mozilla/5.0 (compatible; Yahoo! Slurp; http://help.yahoo.com/help/us/ysearch/slurp)",
    ],
)
def test_non_human_client_does_not_send_conversion(monkeypatch, user_agent):
    sent = setup_facebook_mocks(monkeypatch)
    tasks = BackgroundTasks()

    fb.send_conversion_event(
        event_name="PageView",
        request=make_request(
            path="/public/v1/screening/",
            query_string="postal_code=90210",
            user_agent=user_agent,
        ),
        # a match key does not turn a probe into a conversion
        email="not-a-person@example.com",
        background_tasks=tasks,
    )

    assert sent == []
    assert tasks.tasks == []


@pytest.mark.parametrize(
    "user_agent",
    [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
        # in-app browsers are the traffic CAPI is for
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/21F79 [FBAN/FBIOS;FBAV/500.0.0.0.0;]",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/21F79 Instagram 350.0.0.0.0",
        # `bot` as a substring would drop this phone
        "Mozilla/5.0 (Linux; Android 11; CUBOT NOTE 20) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36",
    ],
)
def test_real_client_still_sends(monkeypatch, user_agent):
    sent = setup_facebook_mocks(monkeypatch)

    fb.send_conversion_event(
        event_name="PageView",
        request=make_request(user_agent=user_agent),
    )

    assert len(sent) == 1


def test_http_library_still_sends(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    fb.send_conversion_event(
        event_name="PageView",
        request=make_request(user_agent="curl/8.7.1"),
    )

    event = sent[0]["data"][0]
    assert event["event_name"] == "PageView"
    assert event["user_data"]["client_user_agent"] == "curl/8.7.1"


def test_blank_user_agent_still_sends(monkeypatch):
    "a stripped user agent is not evidence of a probe or a crawler"

    sent = setup_facebook_mocks(monkeypatch)

    fb.send_conversion_event(
        event_name="PageView",
        request=make_request(user_agent=""),
    )

    assert len(sent) == 1


def test_pageview_sends_event_with_query_params_preferred(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    request = make_request(
        path="/screening",
        query_string="fbp=ABC123&fbc=fb.1.1234567890.CLICKID.AQIAAQMA",
    )

    fb.send_conversion_event(event_name="PageView", request=request)

    data = sent[0]["data"][0]
    assert data["event_name"] == "PageView"
    assert data["action_source"] == fb.ActionSource.WEBSITE.value
    assert str(request.url) in data["event_source_url"]
    assert isinstance(data["event_time"], int)

    # user data
    user = data["user_data"]
    assert user["fbp"] == "ABC123"
    assert user["fbc"] == "fb.1.1234567890.CLICKID.AQIAAQMA"


def test_purchase_sends_event_with_cookie_fallback(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    # cookies only, no query params
    request = make_request(
        cookies="_fbp=FBP_COOKIE; _fbc=FBC_COOKIE",
    )

    fb.send_conversion_event(
        event_name="Purchase", request=request, value_in_cents=1234, currency="USD"
    )

    data = sent[0]["data"][0]
    user = data["user_data"]
    assert user["fbp"] == "FBP_COOKIE"
    assert user["fbc"] == "FBC_COOKIE"

    custom = data["custom_data"]
    assert custom["value"] == 12.34
    assert custom["currency"] == "usd"


def test_missing_attribution_does_not_generate_browser_id(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    fb.send_conversion_event(
        event_name="PageView",
        request=make_request(),
        email="viewer@example.com",
    )

    user = sent[0]["data"][0]["user_data"]
    assert "fbp" not in user
    assert "fbc" not in user


def test_fbclid_is_expanded_into_fbc(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    request = make_request(query_string="fbclid=CLICKID", host="militia.movie")

    fb.send_conversion_event(event_name="PageView", request=request)

    # subdomain index of 1 means the cookie belongs on the eTLD+1, and the trailing
    # appendix is the version metadata Meta expects on server-generated click ids
    fbc = sent[0]["data"][0]["user_data"]["fbc"]
    assert fbc.startswith("fb.1.")
    assert ".CLICKID." in fbc


def test_resolve_fbc_uses_forwarded_query_params():
    """
    `/pending` and `/free-access` XHRs forward `fbclid` on the query string via the request
    interceptor, and that has to resolve and beat the cookie-only fallback.
    """

    request = make_request(path=REQUEST_PATH, query_string="fbclid=CLICKID")
    fbc = fb.resolve_fbc(request)

    assert fbc is not None
    assert fbc.startswith("fb.1.")
    assert ".CLICKID." in fbc


def test_resolve_fbc_prefers_forwarded_click_over_stale_cookie():
    "the `_fbc` cookie lives ~90 days, so it can hold an older click than the one that just landed"

    request = make_request(
        path=REQUEST_PATH,
        query_string="fbclid=NEWCLICK",
        cookies="_fbc=fb.1.111.OLDCLICK",
    )
    fbc = fb.resolve_fbc(request)

    assert fbc is not None
    assert ".NEWCLICK." in fbc


def test_resolve_fbc_falls_back_to_cookie_without_forwarded_params():
    "orders created without forwarded query params still resolve from the cookie"

    request = make_request(path=REQUEST_PATH, cookies="_fbc=FBC_COOKIE")

    assert fb.resolve_fbc(request) == "FBC_COOKIE"


def test_invalid_phone_drops_only_the_phone(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    fb.send_conversion_event(
        event_name="Purchase",
        request=make_request(),
        email="buyer@example.com",
        phone="not a phone number",
    )

    # the event still has to reach Meta; an unusable phone costs us one match key, not the sale
    user = sent[0]["data"][0]["user_data"]
    assert "ph" not in user
    assert user["em"]


def test_valid_phone_is_hashed_in_e164(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    fb.send_conversion_event(
        event_name="Purchase",
        request=make_request(),
        phone="(415) 626-3335",
    )

    # the country code has to be prepended before hashing or the match key never lines up
    expected = hashlib.sha256(b"14156263335").hexdigest()

    assert sent[0]["data"][0]["user_data"]["ph"] == [expected]


def test_send_failure_is_reported_and_swallowed(monkeypatch):
    captured = []

    def capture_exception():
        captured.append(sys.exc_info()[1])

    monkeypatch.setattr(fb.sentry_sdk, "capture_exception", capture_exception)
    setup_facebook_mocks(monkeypatch, error=RuntimeError("boom"))

    fb.send_conversion_event(event_name="PageView", request=make_request())

    assert len(captured) == 1
    assert isinstance(captured[0], RuntimeError)


def test_phone_uses_buyers_country(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    fb.send_conversion_event(
        event_name="Purchase",
        request=make_request(),
        phone="22 622 15 00",
        country="pl",
    )

    assert sent[0]["data"][0]["user_data"]["ph"] == [
        hashlib.sha256(b"48226221500").hexdigest()
    ]


def test_explicit_fbc_survives_redirect(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)

    fb.send_conversion_event(
        event_name="Purchase",
        request=make_request(cookies="_fbc=STALE_COOKIE"),
        fbc="fb.1.1234567890000.SAVED_CLICK",
        event_id="order-123",
    )

    event = sent[0]["data"][0]
    assert event["user_data"]["fbc"] == "fb.1.1234567890000.SAVED_CLICK"
    assert event["event_id"] == "order-123"


@pytest.mark.asyncio
async def test_background_send_preserves_test_event_code(monkeypatch):
    sent = setup_facebook_mocks(monkeypatch)
    monkeypatch.setattr(fb, "TEST_EVENT_CODE_OVERRIDE", None)
    tasks = BackgroundTasks()

    fb.set_test_event_code("TEST123")
    fb.send_conversion_event(
        event_name="PageView", request=make_request(), background_tasks=tasks
    )
    fb.set_test_event_code(None)
    assert sent == []

    await tasks()

    assert sent[0]["test_event_code"] == "TEST123"
    fb.send_conversion_event(event_name="PageView", request=make_request())
    assert "test_event_code" not in sent[1]
