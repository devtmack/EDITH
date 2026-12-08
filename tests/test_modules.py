from types import SimpleNamespace

import httpx

from edith.config import Settings
from edith.modules import email_gravatar, email_hibp, email_holehe, username_maigret
from edith.modules.email_hibp import HibpModule


def _maigret_result(state, check_type="message", ids=None, similar=False, **extra):
    status = SimpleNamespace(status=SimpleNamespace(value=state), ids_data=ids, tags=["social"], site_url_user="")
    site = SimpleNamespace(check_type=check_type, url_main="https://www.site.example/", tags=["social"])
    return {"status": status, "site": site, "url_user": "https://site.example/u", "is_similar": similar, **extra}


def test_maigret_confidence_and_filtering():
    res = username_maigret.findings_from_results({
        "Parsed": _maigret_result("Claimed", ids={"fullname": "Jane Doe", "location": "Norfolk"},
                                  ids_usernames={"jdoe": "username"}, ids_links=["https://x.example/jdoe"]),
        "Message": _maigret_result("Claimed"),
        "StatusCode": _maigret_result("Claimed", check_type="status_code"),
        "Similar": _maigret_result("Claimed", similar=True),
        "Missing": _maigret_result("Available"),
        "Blocked": _maigret_result("Unknown"),
    })
    by = {f.site: f for f in res.findings}
    assert set(by) == {"Parsed", "Message", "StatusCode", "Similar"}
    assert by["Parsed"].confidence == "high"
    assert by["Parsed"].data["names"] == ["Jane Doe"]
    assert by["Parsed"].data["usernames"] == ["jdoe"]
    assert by["Parsed"].data["domain"] == "site.example"
    assert by["Message"].confidence == "medium"
    assert by["StatusCode"].confidence == "low"
    assert by["Similar"].confidence == "low"
    assert res.stats["unknown"] == 1 and res.stats["found"] == 4 and res.stats["checked"] == 6


def test_holehe_results():
    res = email_holehe.findings_from_results([
        {"name": "twitter", "domain": "twitter.com", "exists": True, "rateLimit": False,
         "emailrecovery": "j***@gmail.com", "phoneNumber": None, "others": None},
        {"name": "spotify", "domain": "spotify.com", "exists": False, "rateLimit": False},
        {"name": "amazon", "domain": "amazon.com", "exists": False, "rateLimit": True},
    ])
    assert [f.site for f in res.findings] == ["twitter.com"]
    assert res.findings[0].data["emailrecovery"] == "j***@gmail.com"
    assert {k: res.stats[k] for k in ("checked", "found", "not_found", "unknown")} == {
        "checked": 3, "found": 1, "not_found": 1, "unknown": 1}
    assert res.stats["failed_sites"] == {"amazon.com": "rate-limited"}
    assert res.message == "Registered on 1 of 2 sites that answered; 1 could not be checked (1 rate-limited)"


def test_holehe_skips_password_recovery_checks_by_default():
    names = {f.__name__ for f in email_holehe._checks(False)}
    assert names and not names & set(email_holehe.PASSWORD_RECOVERY_CHECKS)


def test_hibp_off_without_key():
    assert HibpModule().enabled(Settings()) == (False, "Off: no HIBP_API_KEY set")
    assert HibpModule().enabled(Settings(hibp_api_key="k"))[0]


def test_hibp_lists_breach_names_and_data_types_only():
    seen = {}

    def handler(request):
        seen["key"] = request.headers.get("hibp-api-key")
        seen["url"] = str(request.url)
        return httpx.Response(200, json=[
            {"Name": "Adobe", "Title": "Adobe", "Domain": "adobe.com", "BreachDate": "2013-10-04",
             "PwnCount": 152445165, "DataClasses": ["Email addresses", "Passwords", "Password hints"],
             "IsVerified": True, "Description": "<a href='x'>In October 2013</a> ..."},
            {"Name": "Spam", "Title": "Some spam list", "BreachDate": "2017-01-01",
             "DataClasses": ["Email addresses"], "IsVerified": False, "IsSpamList": True},
        ])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = HibpModule().run("a+b@example.com", Settings(hibp_api_key="secret"), client=client)
    assert seen["key"] == "secret"
    assert "a%2Bb%40example.com" in seen["url"] and "truncateResponse=false" in seen["url"]
    by = {f.site: f for f in res.findings}
    adobe, spam = by["Adobe"], by["Some spam list"]
    assert adobe.confidence == "high" and spam.confidence == "low"
    assert adobe.data["data_classes"] == ["Email addresses", "Passwords", "Password hints"]
    assert "<a" not in adobe.data["description"]
    assert "spam list" in spam.data["flags"]


def test_hibp_not_found_and_bad_key():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    assert HibpModule().run("x@example.com", Settings(hibp_api_key="k"), client=client).findings == []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    try:
        HibpModule().run("x@example.com", Settings(hibp_api_key="k"), client=client)
    except RuntimeError as e:
        assert "401" in str(e)
    else:
        raise AssertionError("expected failure")


def test_gravatar_profile():
    profile = {"display_name": "Jane Doe", "location": "Virginia", "profile_url": "https://gravatar.com/jdoe",
               "verified_accounts": [{"service_label": "GitHub", "url": "https://github.com/jdoe"}]}
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=profile)))
    res = email_gravatar.GravatarModule().run("Jane@Example.com ", Settings(), client=client)
    f = res.findings[0]
    assert f.data["names"] == ["Jane Doe"] and "https://github.com/jdoe" in f.data["links"]
    assert email_gravatar.email_hash("Jane@Example.com ") == email_gravatar.email_hash("jane@example.com")
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    assert email_gravatar.GravatarModule().run("x@example.com", Settings(), client=client).findings == []
