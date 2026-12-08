"""Saved-profile store: data model, encryption at rest, and case ingest.

Runs without the web app's dependencies (stdlib sqlite + cryptography)."""

import base64
import sqlite3

import pytest

from edith.db import Database
from edith.inputs import InvalidQuery
from edith.modules import Finding
from edith.profiles import (
    DecryptError,
    NotFound,
    ProfileKeyError,
    ProfileSettings,
    ProfileStore,
    Source,
    generate_key,
)
from edith.profiles.crypto import decode_key
from edith.profiles.identifiers import normalize_identifier
from edith.profiles.ingest import ingest_case, profiles_for_case

KEY = decode_key(generate_key())


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "profiles.db")


@pytest.fixture
def store(path):
    s = ProfileStore(path, KEY)
    yield s
    s.close()


def test_profile_round_trip(store):
    pid = store.create_profile("John Doe", notes="met at con")
    iid = store.add_identifier(pid, "username", "@JohnDoe123", Source(module="manual"))
    store.add_identifier(pid, "email", "John.Doe@Example.com")
    store.add_fact(pid, "location", "Norfolk, VA", Source(module="maigret", site="GitHub"))
    p = store.get_profile(pid)
    assert p.label == "John Doe" and p.notes == "met at con"
    vals = {(pi.identifier.kind, pi.identifier.value) for pi in p.identifiers}
    assert vals == {("username", "JohnDoe123"), ("email", "john.doe@example.com")}
    assert all(pi.confirm == "unset" for pi in p.identifiers)
    assert p.facts[0].attribute == "location" and p.facts[0].sources[0].site == "GitHub"
    # case-insensitive match back to the same identifier
    assert store.find_identifier("username", "johndoe123").id == iid


def test_later_lookup_reads_back_saved_profile(store):
    pid = store.create_profile("Target")
    store.add_identifier(pid, "email", "t@example.com")
    matches = store.find_profiles("email", "T@EXAMPLE.COM")
    assert [m.profile.id for m in matches] == [pid]
    assert matches[0].profile.label == "Target" and matches[0].profile.identifier_count == 1
    assert store.find_profiles("email", "other@example.com") == []


def test_many_to_many(store):
    a, b = store.create_profile("A"), store.create_profile("B")
    shared = store.add_identifier(a, "ip", "203.0.113.7")
    assert store.add_identifier(b, "ip", "203.0.113.7") == shared
    store.add_identifier(a, "username", "alpha")
    pa = store.get_profile(a)
    ip = next(pi for pi in pa.identifiers if pi.identifier.kind == "ip")
    assert ip.shared_with == [b]
    assert {m.profile.id for m in store.find_profiles("ip", "203.0.113.7")} == {a, b}


def test_confirm_states_and_no_sticks(store):
    pid = store.create_profile("P")
    iid = store.add_identifier(pid, "username", "maybeme")
    with pytest.raises(ValueError):
        store.set_identifier_confirm(pid, iid, "probably")
    store.set_identifier_confirm(pid, iid, "no")
    # found again by a later search: source added, "no" kept
    store.add_identifier(pid, "username", "MaybeMe", Source(module="maigret", site="Reddit"))
    pi = store.get_profile(pid).identifiers[0]
    assert pi.confirm == "no" and pi.confirmed_at and pi.sources[-1].site == "Reddit"
    fid = store.add_fact(pid, "employer", "Acme")
    store.set_fact_confirm(fid, "maybe")
    assert store.get_profile(pid).facts[0].confirm == "maybe"
    store.set_fact_confirm(fid, "unset")
    assert store.get_profile(pid).facts[0].confirmed_at is None


def test_sources_dedupe(store):
    pid = store.create_profile("P")
    s = Source(module="holehe", site="spotify.com", case_id=1, finding_id=9)
    store.add_identifier(pid, "email", "x@example.com", s)
    store.add_identifier(pid, "email", "x@example.com", s)
    store.add_fact(pid, "location", "Norfolk", s)
    store.add_fact(pid, "location", "  norfolk ", s)
    p = store.get_profile(pid)
    assert len(p.identifiers[0].sources) == 1
    assert len(p.facts) == 1 and len(p.facts[0].sources) == 1


def test_identifier_links_and_graph(store):
    pid = store.create_profile("P")
    u = store.add_identifier(pid, "username", "johndoe123")
    e = store.add_identifier(pid, "email", "jd@example.com")
    other = store.create_profile("Q")
    far = store.add_identifier(other, "account", "discord:doedoe536")
    l1 = store.link_identifiers(e, u, "registered_with", Source(module="holehe"))
    assert store.link_identifiers(u, e, "registered_with") == l1  # undirected, deduped
    l2 = store.link_identifiers(u, far, "same_handle_pattern")
    g = store.graph(pid)
    assert {ln.id for ln in g.links} == {l1, l2}
    assert [i.value for i in g.outside] == ["discord:doedoe536"]
    store.set_link_confirm(l2, "no")
    g = store.graph(pid)
    assert {ln.id for ln in g.links} == {l1} and g.outside == []
    with pytest.raises(ValueError):
        store.link_identifiers(u, u, "self")
    with pytest.raises(ValueError):
        store.link_identifiers(u, e, "Bad Relation")


def test_merge_profiles(store):
    a, b = store.create_profile("A", notes="one"), store.create_profile("B", notes="two")
    store.add_identifier(a, "username", "same", confirm="maybe")
    store.add_identifier(b, "username", "same", Source(module="maigret"), confirm="yes")
    store.add_identifier(b, "email", "b@example.com")
    store.add_fact(b, "location", "Richmond")
    store.merge_profiles(a, b)
    with pytest.raises(NotFound):
        store.get_profile(b)
    p = store.get_profile(a)
    by_val = {pi.identifier.value: pi for pi in p.identifiers}
    assert by_val["same"].confirm == "yes" and by_val["same"].sources[0].module == "maigret"
    assert "b@example.com" in by_val and p.facts[0].value == "Richmond"
    assert p.notes == "one\n\ntwo"


def test_delete_cleans_up_orphans(store):
    a, b = store.create_profile("A"), store.create_profile("B")
    shared = store.add_identifier(a, "email", "s@example.com")
    store.add_identifier(b, "email", "s@example.com")
    only_a = store.add_identifier(a, "username", "onlya")
    store.link_identifiers(shared, only_a, "seen_with")
    store.delete_profile(a)
    assert store.find_identifier("username", "onlya") is None
    assert store.find_identifier("email", "s@example.com").id == shared
    assert store.links_for(shared) == []


def test_identifier_validation():
    assert normalize_identifier("ip", "::ffff:192.0.2.1").display == "192.0.2.1"
    assert normalize_identifier("ip", "2001:DB8:0:0::1").display == "2001:db8::1"
    assert normalize_identifier("account", "Instagram:@JohnDoe").display == "instagram:JohnDoe"
    assert normalize_identifier("account", "instagram:johndoe").canonical == "instagram:johndoe"
    assert normalize_identifier("url", "https://www.GitHub.com/jd/").canonical == "github.com/jd"
    for kind, bad in [("ip", "999.1.1.1"), ("email", "nope"), ("account", "nohandle"),
                      ("url", "javascript:alert(1)"), ("username", "has space"), ("color", "red")]:
        with pytest.raises(InvalidQuery):
            normalize_identifier(kind, bad)


def test_phone_identifier():
    pytest.importorskip("phonenumbers")
    assert normalize_identifier("phone", "(757) 555-0100").display == "+17575550100"


# ---- security ----------------------------------------------------------------

def test_nothing_readable_on_disk(store, path):
    pid = store.create_profile("Zebulon Quixote")
    store.add_identifier(pid, "email", "zebulon.secret@example.com", Source(module="manual", note="tipster"))
    store.add_identifier(pid, "ip", "198.51.100.42")
    store.add_fact(pid, "employer", "Hushhush Industries")
    store.close()
    raw = b""
    for suffix in ("", "-wal", "-shm"):
        try:
            with open(path + suffix, "rb") as fh:
                raw += fh.read()
        except FileNotFoundError:
            pass
    for secret in (b"Zebulon", b"zebulon.secret", b"198.51.100.42", b"Hushhush", b"tipster"):
        assert secret not in raw


def test_file_is_owner_only(store, path):
    import os
    import stat

    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_wrong_key_refused(store, path):
    store.create_profile("X")
    store.close()
    with pytest.raises(ProfileKeyError):
        ProfileStore(path, decode_key(generate_key()))


def test_moved_ciphertext_fails(store, path):
    a = store.create_profile("Alice")
    b = store.create_profile("Bob")
    conn = sqlite3.connect(path)
    label_a = conn.execute("SELECT label FROM profiles WHERE id=?", (a,)).fetchone()[0]
    conn.execute("UPDATE profiles SET label=? WHERE id=?", (label_a, b))
    conn.commit()
    conn.close()
    with pytest.raises(DecryptError):
        store.get_profile(b)


def test_rotate_key(store, path):
    pid = store.create_profile("Rotate Me")
    iid = store.add_identifier(pid, "email", "r@example.com", Source(module="manual"))
    u = store.add_identifier(pid, "username", "rot")
    store.link_identifiers(iid, u, "seen_with", Source(module="manual"))
    store.add_fact(pid, "location", "Harrisonburg")
    new = decode_key(generate_key())
    store.rotate_key(new)
    assert store.find_profiles("email", "r@example.com")[0].profile.label == "Rotate Me"
    store.close()
    with pytest.raises(ProfileKeyError):
        ProfileStore(path, KEY)
    s2 = ProfileStore(path, new)
    p = s2.get_profile(pid)
    assert p.facts[0].value == "Harrisonburg" and len(s2.links_for(iid)) == 1
    s2.close()


def test_settings_need_a_key(monkeypatch, tmp_path):
    for k in ("EDITH_PROFILE_KEY", "EDITH_PROFILE_KEY_FILE", "EDITH_PROFILE_DB_PATH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("EDITH_DB_PATH", "/data/edith.db")
    s = ProfileSettings.from_env(env_file=None)
    assert not s.enabled and s.db_path == "/data/profiles.db"
    with pytest.raises(ProfileKeyError):
        s.master_key()
    keyfile = tmp_path / "k"
    keyfile.write_text(generate_key())
    monkeypatch.setenv("EDITH_PROFILE_KEY_FILE", str(keyfile))
    s = ProfileSettings.from_env(env_file=None)
    assert s.enabled and len(s.master_key()) == 32 and "set" in repr(s) and s.key not in repr(s)
    monkeypatch.setenv("EDITH_PROFILE_KEY", base64.urlsafe_b64encode(b"short").decode())
    with pytest.raises(ProfileKeyError):
        ProfileSettings.from_env(env_file=None).master_key()


# ---- ingest from cases ----------------------------------------------------------

def test_ingest_case_and_read_back(store):
    db = Database(":memory:")
    cid = db.create_case("username", "johndoe123")
    job = db.create_job(cid, "maigret")
    db.add_findings(cid, job, "maigret", [
        Finding(site="GitHub", url="https://github.com/johndoe123", confidence="high",
                data={"domain": "github.com", "names": ["John Doe"], "usernames": ["jdoe_alt"],
                      "links": ["https://johndoe.example"], "locations": ["Norfolk, VA"],
                      "phones": ["+1 757 555 0100"], "avatars": ["https://avatars.example/jd.png"],
                      "work": ["Acme"], "bio": "Hi.", "events": [{"date": "2015-06-01", "what": "Account created"}]}),
        Finding(site="Google", url="https://google.com/search?q=x", confidence="low", data={"lead": True}),
    ])
    ecid = db.create_case("email", "jd@example.com", parent_id=cid)
    ejob = db.create_job(ecid, "xposedornot")
    db.add_findings(ecid, ejob, "xposedornot", [Finding(site="Adobe", confidence="high", data={"breach": "Adobe"})])
    hjob = db.create_job(ecid, "holehe")
    db.add_findings(ecid, hjob, "holehe", [Finding(site="spotify.com", confidence="high",
                                                   data={"domain": "spotify.com"})])

    pid = store.create_profile("John Doe")
    assert profiles_for_case(store, db, cid) == []
    report = ingest_case(store, db, cid, pid)
    assert report.identifiers and report.facts and report.links

    p = store.get_profile(pid)
    vals = {(pi.identifier.kind, pi.identifier.value) for pi in p.identifiers}
    assert {("username", "johndoe123"), ("email", "jd@example.com"), ("account", "github.com:johndoe123"),
            ("username", "jdoe_alt"), ("name", "John Doe"), ("url", "https://johndoe.example")} <= vals
    assert not any("google" in v for _, v in vals)  # leads skipped
    facts = {(f.attribute, f.value) for f in p.facts}
    assert {("location", "Norfolk, VA"), ("breach", "Adobe"), ("registered_with_email", "spotify.com")} <= facts
    assert {("picture", "https://avatars.example/jd.png"), ("work", "Acme"), ("bio", "Hi."),
            ("activity", "2015-06-01 Account created")} <= facts
    assert any(k == "phone" for k, _ in vals)
    assert all(pi.confirm == "unset" for pi in p.identifiers)

    # mark something wrong, ingest again: the mark holds
    alt = next(pi for pi in p.identifiers if pi.identifier.value == "jdoe_alt")
    store.set_identifier_confirm(pid, alt.identifier.id, "no")
    ingest_case(store, db, cid, pid)
    p2 = store.get_profile(pid)
    assert next(pi for pi in p2.identifiers if pi.identifier.value == "jdoe_alt").confirm == "no"
    assert len(p2.identifiers) == len(p.identifiers)

    # a later search on the email finds the saved profile
    later = db.create_case("email", "JD@example.com")
    assert [m.profile.id for m in profiles_for_case(store, db, later)] == [pid]
