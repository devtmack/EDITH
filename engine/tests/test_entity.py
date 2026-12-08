import pytest

from edith_engine.model import Entity, InvalidEntity, Kind, canonicalize, entity_id


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        (Kind.USERNAME, "@DevtMack", "devtmack"),
        (Kind.USERNAME, "https://github.com/devtmack/", "devtmack"),
        (Kind.USERNAME, "github.com/devtmack", "devtmack"),
        (Kind.EMAIL, "  Foo@Bar.COM ", "foo@bar.com"),
        (Kind.EMAIL, "mailto:A@B.co", "a@b.co"),
        (Kind.NAME, "  John   DOE ", "john doe"),
        (Kind.URL, "HTTPS://WWW.Example.com/a/?utm_source=x&b=2#frag", "https://example.com/a?b=2"),
        (Kind.URL, "example.com", "https://example.com/"),
        (Kind.DOMAIN, "https://www.Example.com/x", "example.com"),
        (Kind.IP, "2001:0DB8::0001", "2001:db8::1"),
        (Kind.ACCOUNT, "https://github.com/DevtMack", "github.com:devtmack"),
        (Kind.ACCOUNT, "github.com:DevtMack", "github.com:devtmack"),
        (Kind.BREACH, "Adobe 2013", "adobe-2013"),
        (Kind.PGP_KEY, "0x ABCD EF01 2345 6789", "ABCDEF0123456789"),
        (Kind.LOCATION, "  Richmond,   VA ", "richmond, va"),
        (Kind.PERSON, "email:Foo@Bar.com", "email:foo@bar.com"),
    ],
)
def test_canonical_values(kind, raw, expected):
    assert canonicalize(kind, raw) == expected


def test_phone_is_normalized_to_e164():
    assert canonicalize(Kind.PHONE, "+1 650-253-0000") == "+16502530000"
    assert canonicalize(Kind.PHONE, "(650) 253-0000") == "+16502530000"
    assert canonicalize(Kind.PHONE, "07911 123456", region="GB") == "+447911123456"


def test_phone_rejects_nonsense():
    with pytest.raises(InvalidEntity):
        canonicalize(Kind.PHONE, "12345")
    with pytest.raises(InvalidEntity):
        canonicalize(Kind.EMAIL, "not-an-email")
    with pytest.raises(InvalidEntity):
        canonicalize(Kind.USERNAME, "two words")


def test_empty_values_are_invalid():
    for kind in (Kind.EMAIL, Kind.USERNAME, Kind.NAME, Kind.BREACH):
        with pytest.raises(InvalidEntity):
            canonicalize(kind, "   ")


def test_entity_id_is_deterministic_and_kind_scoped():
    a = Entity(kind=Kind.EMAIL, value="A@B.com")
    b = Entity(kind=Kind.EMAIL, value="a@b.com")
    assert a.id == b.id == entity_id(Kind.EMAIL, "a@b.com")

    username = Entity(kind=Kind.USERNAME, value="a@b.com")
    assert username.id != a.id, "same string, different kind, different node"


def test_entity_keeps_the_raw_display_value():
    e = Entity(kind=Kind.USERNAME, value="@DevtMack")
    assert e.value == "devtmack"
    assert e.display == "@DevtMack"
    assert str(e) == "@DevtMack"
    assert e.key == ("username", "devtmack")


def test_entity_attrs_are_carried():
    e = Entity(kind=Kind.ACCOUNT, value="github.com:devtmack", attrs={"verified": True})
    assert e.attrs["verified"] is True


def test_a_url_whose_host_is_not_a_host_is_rejected():
    for bad in (
        "https://+1 (847) 829-2963/",
        "https://not a host/",
        "https://-leading-hyphen.com/",
        "https://exa_mple.com/",
    ):
        with pytest.raises(InvalidEntity):
            canonicalize(Kind.URL, bad)
    assert canonicalize(Kind.URL, "https://sub.example.co.uk/a") == "https://sub.example.co.uk/a"
    # IDN hosts are legitimate and must survive in their unicode form
    assert "münchen.de" in canonicalize(Kind.URL, "https://münchen.de/")
