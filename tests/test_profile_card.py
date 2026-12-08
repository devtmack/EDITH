"""The person card: each field's ladder, the place fallback, and honest provenance."""

from edith.profiles.card import CONFIRMED, DERIVED, GUESSED, UNKNOWN, normalize_place, resolve_card
from edith.profiles.store import Fact, Identifier, Profile, ProfileIdentifier, Source

T = "2026-01-01T00:00:00Z"


def ident(kind, value, confirm="unset", sources=1, iid="i1", shared=()):
    return ProfileIdentifier(
        identifier=Identifier(id=iid, kind=kind, value=value), confirm=confirm,
        sources=[Source(module=f"m{i}", site=f"site{i}") for i in range(sources)],
        created_at=T, updated_at=T, confirmed_at=None, shared_with=list(shared))


def fact(attribute, value, confirm="unset", sources=1, fid="f1"):
    return Fact(id=fid, profile_id="p", attribute=attribute, value=value, confirm=confirm,
                sources=[Source(module=f"m{i}", site=f"site{i}") for i in range(sources)],
                created_at=T, updated_at=T, confirmed_at=None)


def person(label="", identifiers=(), facts=()):
    return Profile(id="p", label=label, notes="", created_at=T, updated_at=T,
                   identifiers=list(identifiers), facts=list(facts))


# ---- place names ------------------------------------------------------------------


def test_place_names_shrink_to_city_and_region():
    assert normalize_place("Richmond, Virginia, United States") == "Richmond, VA"
    assert normalize_place("Richmond, VA") == "Richmond, VA"
    assert normalize_place("richmond, virginia") == "richmond, VA"
    assert normalize_place("Portland, Oregon, USA") == "Portland, OR"
    assert normalize_place("123 Main St, Richmond, VA 23220") == "Richmond, VA"  # no invented street
    assert normalize_place("London") == "London"
    assert normalize_place("Paris, France") == "Paris"
    assert normalize_place("") == ""


# ---- an empty profile -------------------------------------------------------------


def test_nothing_known_is_said_plainly():
    card = resolve_card(person())
    assert card.anchors == 0
    for f in (card.name, card.picture, card.primary_ip, card.home_address, card.frequent_address, card.pin):
        assert f.value == "" and f.state == UNKNOWN and f.why


# ---- name -------------------------------------------------------------------------


def test_name_ladder():
    card = resolve_card(person(identifiers=[ident("name", "Jane Roe")]))
    assert (card.name.value, card.name.state) == ("Jane Roe", DERIVED)
    assert card.name.sources == ("site0",)
    # a name you confirmed beats the profile label
    card = resolve_card(person(label="JD", identifiers=[ident("name", "Jane Roe", confirm="yes")]))
    assert (card.name.value, card.name.state) == ("Jane Roe", CONFIRMED)
    # the name you gave the profile beats an unconfirmed name
    assert resolve_card(person(label="JD", identifiers=[ident("name", "Jane Roe")])).name.value == "JD"
    # with nothing else, a handle is a guess
    card = resolve_card(person(identifiers=[ident("username", "jroe91")]))
    assert (card.name.value, card.name.state) == ("jroe91", GUESSED)


# ---- picture and ip ---------------------------------------------------------------


def test_picture_is_only_used_when_a_source_published_one():
    assert resolve_card(person()).picture.value == ""
    card = resolve_card(person(facts=[fact("picture", "https://example.com/a.png", confirm="yes")]))
    assert (card.picture.value, card.picture.state) == ("https://example.com/a.png", CONFIRMED)


def test_primary_ip_prefers_yes_then_the_most_reported():
    card = resolve_card(person(identifiers=[
        ident("ip", "203.0.113.9", sources=1, iid="a"),
        ident("ip", "198.51.100.4", sources=3, iid="b", shared=["p", "other"]),
    ]))
    assert card.primary_ip.value == "198.51.100.4" and "other profile" in card.primary_ip.why
    card = resolve_card(person(identifiers=[
        ident("ip", "203.0.113.9", confirm="no"), ident("ip", "198.51.100.4", confirm="yes")]))
    assert card.primary_ip.value == "198.51.100.4" and card.primary_ip.state == CONFIRMED


# ---- addresses and the pin --------------------------------------------------------


def test_home_address_wins_when_it_exists():
    card = resolve_card(person(facts=[
        fact("location", "Richmond, Virginia, USA", fid="l"),
        fact("address", "12 E Main St, Richmond, VA 23219", confirm="yes", fid="a"),
    ]))
    assert card.home_address.state == CONFIRMED
    assert card.pin.value == "Richmond, VA"  # the pin never shows a street it wasn't given as home
    assert card.frequent_address.value == "Richmond, VA"


def test_frequent_address_groups_spellings_and_counts_sources():
    card = resolve_card(person(facts=[
        fact("location", "Richmond, Virginia, United States", sources=1, fid="l1"),
        fact("location", "Richmond, VA", sources=3, fid="l2"),
        fact("location", "Denver, CO", sources=1, fid="l3"),
    ]))
    assert card.frequent_address.value == "Richmond, VA"
    assert card.frequent_address.state == DERIVED
    assert set(card.frequent_address.sources) == {"site0", "site1", "site2"}
    assert card.pin.value == "Richmond, VA"


def test_pin_falls_back_to_the_smallest_place():
    card = resolve_card(person(facts=[fact("location", "Portland, Oregon, USA")]))
    assert (card.pin.value, card.pin.state) == ("Portland, OR", DERIVED)
    assert resolve_card(person(identifiers=[ident("email", "a@b.com")])).pin.value == ""


def test_anchors_count_only_real_values():
    card = resolve_card(person(label="Jane", facts=[fact("picture", "https://x/y.png")],
                               identifiers=[ident("ip", "203.0.113.9")]))
    assert card.anchors == 3  # name + picture + ip; no address
