import httpx

from edith.config import Settings
from edith.inputs import InvalidQuery, detect_kind, normalize
from edith.modules.leads import LeadsModule, username_candidates
from edith.modules.name_github import GithubNameModule
from edith.modules.phone_info import PhoneInfoModule
from edith.modules.phone_twilio import TwilioLookupModule


def test_detect_and_normalize():
    assert detect_kind("(757) 555-0100") == "phone"
    assert detect_kind("+44 20 7946 0958") == "phone"
    assert detect_kind("John Smith") == "name"
    assert detect_kind("john_smith") == "username"
    assert normalize("phone", "(757) 555-0100") == "+17575550100"
    assert normalize("phone", "020 7946 0958", default_region="GB") == "+442079460958"
    assert normalize("name", "  Mary-Jane   O'Neil ") == "Mary-Jane O'Neil"
    for kind, bad in (("phone", "12"), ("phone", "call me"), ("name", "R2-D2 <script>")):
        try:
            normalize(kind, bad)
        except InvalidQuery:
            pass
        else:
            raise AssertionError(f"{bad!r} accepted as {kind}")


def test_phone_info_offline():
    res = PhoneInfoModule().run("+12024561111", Settings())
    f = res.findings[0]
    assert f.data["region"] == "US" and f.data["formats"]["national"] == "(202) 456-1111"
    assert f.data["time_zones"] == ["America/New_York"]
    assert f.data["line_type"] in {"landline", "landline or mobile"}
    assert f.confidence == "high"


def test_twilio_off_without_credentials_and_parses():
    assert TwilioLookupModule().enabled(Settings())[0] is False
    s = Settings(twilio_account_sid="AC1", twilio_auth_token="t", twilio_caller_name=True)
    seen = {}

    def handler(req):
        seen["url"], seen["auth"] = str(req.url), req.headers.get("authorization")
        return httpx.Response(200, json={
            "valid": True,
            "line_type_intelligence": {"carrier_name": "Verizon Wireless", "type": "mobile"},
            "caller_name": {"caller_name": "SMITH JOHN", "caller_type": "CONSUMER"},
        })

    res = TwilioLookupModule().run("+17575550100", s, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert "%2B17575550100" in seen["url"] or "+17575550100" in seen["url"]
    assert "caller_name" in seen["url"] and seen["auth"].startswith("Basic ")
    f = res.findings[0]
    assert f.data["current_carrier"] == "Verizon Wireless" and f.data["names"] == ["SMITH JOHN"]


def test_github_name_search():
    users = {
        "jsmith": {"login": "jsmith", "name": "John Smith", "location": "Norfolk, VA",
                   "blog": "https://js.example", "twitter_username": "jsmith_x", "html_url": "https://github.com/jsmith"},
        "johnsmith99": {"login": "johnsmith99", "name": "Johnny Smithers", "html_url": "https://github.com/johnsmith99"},
    }

    def handler(req):
        if req.url.path == "/search/users":
            assert 'fullname:"John Smith"' in req.url.params["q"]
            return httpx.Response(200, json={"total_count": 2, "items": [{"login": u} for u in users]})
        return httpx.Response(200, json=users[req.url.path.rsplit("/", 1)[1]])

    res = GithubNameModule().run("John Smith", Settings(), client=httpx.Client(transport=httpx.MockTransport(handler)))
    by = {f.site: f for f in res.findings}
    assert by["GitHub: jsmith"].confidence == "medium"
    assert by["GitHub: johnsmith99"].confidence == "low"
    assert by["GitHub: jsmith"].data["usernames"] == ["jsmith", "jsmith_x"]
    assert "https://x.com/jsmith_x" in by["GitHub: jsmith"].data["links"]


def test_github_rate_limit_is_a_clear_error():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    try:
        GithubNameModule().run("John Smith", Settings(), client=client)
    except RuntimeError as e:
        assert "rate limit" in str(e)
    else:
        raise AssertionError("expected failure")


def test_username_candidates():
    c = username_candidates("José María García")
    assert c[:3] == ["josegarcia", "jose.garcia", "jose_garcia"]
    assert "jgarcia" in c and "jmgarcia" in c
    assert username_candidates("Cher") == ["cher"]


def test_leads_for_phone_and_name():
    phone = LeadsModule().run("+17575550100", Settings(), kind="phone")
    sites = {f.site for f in phone.findings}
    assert 'Google: "757-555-0100"' in sites and 'Bing: "(757) 555-0100"' in sites
    assert all(f.data.get("lead") for f in phone.findings)
    name = LeadsModule().run("John Smith", Settings(), kind="name")
    cand = next(f for f in name.findings if f.data.get("candidates"))
    assert ["username", "jsmith"] in cand.data["candidates"]
