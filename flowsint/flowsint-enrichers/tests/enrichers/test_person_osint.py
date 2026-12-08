"""EDITH engine enrichers (flowsint_enrichers/person_osint). No network: the engine
client is replaced by canned runs in the engine's documented shape, and the graph
service by an in-memory one that merges on (type, nodeKey) like Neo4j does."""

import asyncio

import pytest

from flowsint_core.core.graph.serializer import node_key
from flowsint_enrichers import ENRICHER_REGISTRY, load_all_enrichers
from flowsint_enrichers.person_osint import _client, _engine
from flowsint_types import Email, Individual, Phone, Username

load_all_enrichers()


class FakeGraph:
    """Nodes keyed by (type, nodeKey) and relationships by (from, label, to): the same
    merge rules as core/graph/repository.py, so a re-run that forks a node shows up.
    nodeKey falls back to nodeLabel exactly as the serializer does (node_key)."""

    def __init__(self):
        self.nodes = {}
        self.rels = set()
        self.messages = []

    def create_node_from_flowsint_type(self, node_obj):
        key = (type(node_obj).__name__.lower(), node_key(node_obj))
        props = dict(self.nodes.get(key, {}))
        props.update(node_obj.model_dump(mode="json", exclude_unset=True))
        self.nodes[key] = props

    def create_relationship(self, from_obj, to_obj, rel_label="IS_RELATED_TO"):
        a = (type(from_obj).__name__.lower(), node_key(from_obj))
        b = (type(to_obj).__name__.lower(), node_key(to_obj))
        assert a in self.nodes or node_key(from_obj), (
            "relationship from an unknown node"
        )
        self.rels.add((a, rel_label, b))

    def log_graph_message(self, message):
        self.messages.append(message)

    def flush(self):
        pass


def username_run(**over):
    run = {
        "run_id": "6b449f54708b",
        "status": "complete",
        "reason": "",
        "expanded": ["username_c7ee", "account_5a1c"],
        "entities": [
            {
                "id": "username_c7ee",
                "kind": "username",
                "value": "torvalds",
                "display": "torvalds",
                "attrs": {},
            },
            {
                "id": "account_5a1c",
                "kind": "account",
                "value": "github.com:torvalds",
                "display": "Linus Torvalds",
                "attrs": {"followers": 3, "display_name": "Linus Torvalds"},
            },
            {
                "id": "email_1",
                "kind": "email",
                "value": "linus@example.org",
                "display": "linus@example.org",
                "attrs": {},
            },
            {
                "id": "loc_1",
                "kind": "location",
                "value": "Portland, OR",
                "display": "Portland, OR",
                "attrs": {},
            },
            {
                "id": "avatar_1",
                "kind": "avatar",
                "value": "https://avatars.example/u/1",
                "display": "",
                "attrs": {},
            },
        ],
        "edges": [
            {
                "id": "clm_1",
                "subject": "username_c7ee",
                "predicate": "has_account",
                "object": "account_5a1c",
                "value": None,
                "score": 0.9,
                "label": "likely",
                "status": "unset",
                "source": "github_username",
                "url": "https://github.com/torvalds",
                "raw": "username resolves to a GitHub account",
                "observations": 1,
            },
            {
                "id": "clm_2",
                "subject": "account_5a1c",
                "predicate": "lists_email",
                "object": "email_1",
                "value": None,
                "score": 0.6,
                "label": "possible",
                "status": "yes",
                "source": "github_username",
                "url": "https://github.com/torvalds",
                "raw": "",
                "observations": 1,
            },
            {
                "id": "clm_3",
                "subject": "account_5a1c",
                "predicate": "located_in",
                "object": "loc_1",
                "value": None,
                "score": 0.4,
                "label": "weak",
                "status": "unset",
                "source": "github_username",
                "url": "",
                "raw": "",
                "observations": 1,
            },
            {
                "id": "clm_4",
                "subject": "account_5a1c",
                "predicate": "has_avatar",
                "object": "avatar_1",
                "value": None,
                "score": 0.9,
                "label": "likely",
                "status": "unset",
                "source": "github_username",
                "url": "",
                "raw": "",
                "observations": 1,
            },
            {
                "id": "clm_5",
                "subject": "account_5a1c",
                "predicate": "joined",
                "object": None,
                "value": "2011-09-03",
                "score": 0.9,
                "label": "likely",
                "status": "unset",
                "source": "github_username",
                "url": "",
                "raw": "",
                "observations": 1,
            },
        ],
        "incomplete": ["reddit_username: 429"],
        "errors": [],
    }
    run.update(over)
    return run


def launch(name, node, run, monkeypatch, graph=None, params=None):
    calls = []

    async def fake_run(query, kind, *, depth=1, budget=200):
        calls.append({"query": query, "kind": kind, "depth": depth})
        return run

    monkeypatch.setattr(_client, "run", fake_run)
    graph = graph or FakeGraph()
    enricher = ENRICHER_REGISTRY.get_enricher(
        name, "sketch-1", "scan-1", params=params or {}
    )
    enricher._graph_service = graph
    asyncio.run(enricher.execute([node.model_dump(mode="json")]))
    return graph, calls


def test_all_four_are_registered_with_the_right_inputs():
    listed = {e["name"]: e for e in ENRICHER_REGISTRY.list()}
    for name, input_type in [
        ("edith_username", "Username"),
        ("edith_email", "Email"),
        ("edith_phone", "Phone"),
        ("edith_name", "Individual"),
    ]:
        assert name in listed
        assert listed[name]["inputs"]["type"] == input_type
        assert any(p["name"] == "depth" for p in listed[name]["params_schema"])


def test_username_launch_makes_keyed_accounts_and_typed_edges(monkeypatch):
    seed = Username(value="torvalds")
    graph, calls = launch("edith_username", seed, username_run(), monkeypatch)
    assert calls == [{"query": "torvalds", "kind": "username", "depth": 1}]

    account = graph.nodes[("personaccount", "github.com:torvalds")]
    assert account["display_name"] == "Linus Torvalds"
    assert account["nodeLabel"] == "Linus Torvalds"  # drawn: the name
    assert account["nodeKey"] == "github.com:torvalds"  # merged on: the key
    assert account["confidence"] == 0.9 and account["confidence_label"] == "likely"
    assert account["source_module"] == "github_username"
    assert account["source_claim_ids"] == ["clm_1"]
    assert account["primary_claim_id"] == "clm_1"
    assert (
        account["profile_picture_url"] == "https://avatars.example/u/1"
    )  # avatar is a property
    assert account["joined"] == "2011-09-03"  # a literal fact is a property
    assert (
        "review_state" not in account
    )  # engine says unset: leave the canvas mark alone

    assert (
        graph.nodes[("personemail", "email:linus@example.org")]["review_state"] == "yes"
    )
    assert ("personlocation", "place:portland, or") in graph.nodes
    assert not any(k[0] == "username" for k in graph.nodes)  # the seed isn't copied

    seed_key = ("username", "torvalds")
    assert (
        seed_key,
        "HAS_ACCOUNT__github_username",
        ("personaccount", "github.com:torvalds"),
    ) in graph.rels
    assert (
        ("personaccount", "github.com:torvalds"),
        "LISTS_EMAIL__github_username",
        ("personemail", "email:linus@example.org"),
    ) in graph.rels
    assert not any("avatar" in r[1].lower() for r in graph.rels)


def test_rerun_does_not_fork_nodes_or_clear_a_mark(monkeypatch):
    seed = Username(value="torvalds")
    graph, _ = launch("edith_username", seed, username_run(), monkeypatch)
    # The owner marks the account "no" on the canvas (nodes/edit sets review_state).
    graph.nodes[("personaccount", "github.com:torvalds")]["review_state"] = "no"
    before_nodes, before_rels = set(graph.nodes), set(graph.rels)
    renamed = username_run()
    renamed["entities"][1] = {
        **renamed["entities"][1],
        "display": "Linus B. Torvalds",
        "attrs": {"display_name": "Linus B. Torvalds"},
    }
    launch("edith_username", seed, renamed, monkeypatch, graph=graph)
    assert set(graph.nodes) == before_nodes  # a rename changes the name, not the key
    assert set(graph.rels) == before_rels
    account = graph.nodes[("personaccount", "github.com:torvalds")]
    assert account["display_name"] == "Linus B. Torvalds"
    assert account["nodeLabel"] == "Linus B. Torvalds"
    assert account["review_state"] == "no"


def test_depth_param_is_passed_to_the_engine_and_capped(monkeypatch):
    seed = Email(email="linus@example.org")
    run = username_run(
        entities=[
            {
                "id": "e",
                "kind": "email",
                "value": "linus@example.org",
                "display": "",
                "attrs": {},
            }
        ],
        edges=[],
        incomplete=[],
    )
    _, calls = launch("edith_email", seed, run, monkeypatch, params={"depth": "3"})
    assert calls[0]["depth"] == 3 and calls[0]["kind"] == "email"
    _, calls = launch("edith_email", seed, run, monkeypatch, params={"depth": "9"})
    assert calls[0]["depth"] == 3


def test_three_hop_run_materialises_every_hop_once(monkeypatch):
    seed = Username(value="alice")
    ents = [
        {
            "id": "u",
            "kind": "username",
            "value": "alice",
            "display": "alice",
            "attrs": {},
        }
    ]
    edges = []
    prev = "u"
    for i, (kind, value) in enumerate(
        [
            ("account", "github.com:alice"),
            ("email", "alice@example.org"),
            ("account", "gitlab.com:alice2"),
        ]
    ):
        ents.append(
            {"id": f"n{i}", "kind": kind, "value": value, "display": value, "attrs": {}}
        )
        edges.append(
            {
                "id": f"c{i}",
                "subject": prev,
                "predicate": "linked",
                "object": f"n{i}",
                "value": None,
                "score": 0.5,
                "label": "possible",
                "status": "unset",
                "source": "s",
                "url": "",
                "raw": "",
                "observations": 1,
            }
        )
        prev = f"n{i}"
    # the third hop points back at the first account: one node, two edges
    edges.append(
        {
            "id": "c9",
            "subject": "n2",
            "predicate": "same_as",
            "object": "n0",
            "value": None,
            "score": 0.3,
            "label": "weak",
            "status": "unset",
            "source": "s",
            "url": "",
            "raw": "",
            "observations": 1,
        }
    )
    graph, _ = launch(
        "edith_username",
        seed,
        username_run(entities=ents, edges=edges, incomplete=[]),
        monkeypatch,
        params={"depth": "3"},
    )
    assert sorted(k[1] for k in graph.nodes) == [
        "email:alice@example.org",
        "github.com:alice",
        "gitlab.com:alice2",
    ]
    assert len(graph.rels) == 4


def test_phone_and_name_seeds_attach_to_the_launched_node(monkeypatch):
    phone = Phone(number="+14155550100")
    run = {
        "run_id": "r",
        "status": "complete",
        "entities": [
            {
                "id": "p",
                "kind": "phone",
                "value": "+14155550100",
                "display": "+1 415-555-0100",
                "attrs": {},
            },
            {
                "id": "loc",
                "kind": "location",
                "value": "California",
                "display": "California",
                "attrs": {},
            },
        ],
        "edges": [
            {
                "id": "c",
                "subject": "p",
                "predicate": "located_in",
                "object": "loc",
                "value": None,
                "score": 0.5,
                "label": "possible",
                "status": "unset",
                "source": "phoneinfo",
                "url": "",
                "raw": "",
                "observations": 1,
            }
        ],
        "incomplete": [],
        "errors": [],
    }
    graph, _ = launch("edith_phone", phone, run, monkeypatch)
    assert (
        ("phone", "+14155550100"),
        "LOCATED_IN__phoneinfo",
        ("personlocation", "place:california"),
    ) in graph.rels

    person = Individual(full_name="Ada Lovelace")
    run = {
        "run_id": "r",
        "status": "complete",
        "entities": [
            {
                "id": "name_1",
                "kind": "name",
                "value": "Ada Lovelace",
                "display": "Ada Lovelace",
                "attrs": {},
            },
            {
                "id": "a",
                "kind": "account",
                "value": "github.com:ada",
                "display": "Ada",
                "attrs": {},
            },
        ],
        "edges": [
            {
                "id": "c",
                "subject": "name_1",
                "predicate": "has_account",
                "object": "a",
                "value": None,
                "score": 0.3,
                "label": "weak",
                "status": "unset",
                "source": "github_name",
                "url": "",
                "raw": "",
                "observations": 1,
            }
        ],
        "incomplete": [],
        "errors": [],
    }
    graph, calls = launch("edith_name", person, run, monkeypatch)
    assert calls[0]["kind"] == "name"
    assert (
        ("individual", "Ada Lovelace"),
        "HAS_ACCOUNT__github_name",
        ("personaccount", "github.com:ada"),
    ) in graph.rels


def test_engine_down_logs_couldnt_check_and_writes_nothing(monkeypatch):
    async def boom(*a, **k):
        raise ConnectionError("refused")

    monkeypatch.setattr(_client, "run", boom)
    graph = FakeGraph()
    enricher = ENRICHER_REGISTRY.get_enricher(
        "edith_username", "sketch-1", "scan-1", params={}
    )
    enricher._graph_service = graph
    assert asyncio.run(enricher.execute([{"value": "torvalds"}])) == []
    assert graph.nodes == {} and graph.rels == set()


@pytest.mark.parametrize(
    "pred,src,want",
    [
        ("has_account", "github_username", "HAS_ACCOUNT__github_username"),
        ("lists email", "Gravatar!", "LISTS_EMAIL__gravatar"),
        ("", "", "RELATED_TO"),
    ],
)
def test_relationship_labels(pred, src, want):
    assert _engine.rel_label(pred, src) == want


def test_client_reads_the_engine_url(monkeypatch):
    monkeypatch.delenv("EDITH_ENGINE_URL", raising=False)
    assert _client.base_url() == "http://127.0.0.1:8100"
    monkeypatch.setenv("EDITH_ENGINE_URL", "http://edith-engine:8100/")
    assert _client.base_url() == "http://edith-engine:8100"


# ---- F4: review marks ------------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

from flowsint_enrichers.person_osint import _review  # noqa: E402


@pytest.mark.parametrize(
    "updates,want",
    [
        ({"nodeProperties": {"review_state": "yes"}}, "yes"),
        ({"nodeProperties": {"bio": "x"}}, None),
        ({"nodeLabel": "x"}, None),
        (None, None),
    ],
)
def test_review_state_in(updates, want):
    assert _review.review_state_in(updates) == want


def test_review_state_in_rejects_unknown_marks():
    with pytest.raises(ValueError):
        _review.review_state_in({"nodeProperties": {"review_state": "definitely"}})


class FakeNodes:
    def __init__(self, props):
        self.props = props
        self.updates = []

    def get_nodes_by_ids(self, ids):
        return (
            [SimpleNamespace(nodeProperties=SimpleNamespace(**self.props))]
            if self.props is not None
            else []
        )

    def update_node(self, element_id, updates):
        self.updates.append((element_id, updates))
        return element_id


def test_sync_review_confirms_only_the_primary_claim_and_writes_the_new_score():
    sent = []

    def confirm(cid, state):
        sent.append((cid, state))
        return {"claim_id": cid, "status": state, "score": 1.0, "label": "confirmed"}

    # found by two searches: a "yes" on this node must not confirm the other claim
    nodes = FakeNodes(
        {"source_claim_ids": ["clm_1", "clm_9"], "primary_claim_id": "clm_9"}
    )
    _review.sync_review("s", "4:abc:1", "yes", graph_service=nodes, confirm=confirm)
    assert sent == [("clm_9", "yes")]
    assert nodes.updates == [
        (
            "4:abc:1",
            {"nodeProperties": {"confidence": 1.0, "confidence_label": "confirmed"}},
        )
    ]


def test_sync_review_engine_down_keeps_the_canvas_mark():
    def confirm(cid, state):
        raise ConnectionError("engine down")

    nodes = FakeNodes({"source_claim_ids": ["clm_1"]})
    assert (
        _review.sync_review("s", "n", "no", graph_service=nodes, confirm=confirm) == []
    )
    assert nodes.updates == []  # nothing overwritten


def test_sync_review_without_a_primary_uses_a_lone_claim_but_never_guesses():
    sent = []

    def confirm(cid, state):
        sent.append(cid)
        return {"claim_id": cid, "status": state, "score": 0.0, "label": "rejected"}

    _review.sync_review(
        "s",
        "n",
        "no",
        graph_service=FakeNodes({"source_claim_ids": ["clm_1"]}),
        confirm=confirm,
    )
    assert sent == ["clm_1"]
    two = FakeNodes({"source_claim_ids": ["clm_1", "clm_2"]})
    assert _review.sync_review("s", "n", "no", graph_service=two, confirm=confirm) == []
    assert sent == ["clm_1"] and two.updates == []


def test_sync_review_node_without_engine_claims_is_left_alone():
    nodes = FakeNodes({})
    assert (
        _review.sync_review(
            "s", "n", "maybe", graph_service=nodes, confirm=lambda *a: 1 / 0
        )
        == []
    )
    assert (
        _review.sync_review(
            "s", "n", "maybe", graph_service=FakeNodes(None), confirm=lambda *a: 1 / 0
        )
        == []
    )


# ---- the engine's own answer (tests/fixtures/engine_run_username.json) -------------

import json  # noqa: E402
from pathlib import Path  # noqa: E402

FIXTURE = (
    Path(__file__).resolve().parent.parent / "fixtures" / "engine_run_username.json"
)


def engine_run():
    return json.loads(FIXTURE.read_text())


def test_real_engine_run_plans_four_links_one_avatar_and_handle_level_confidence():
    seed_id, prov, links, facts = _engine.plan(engine_run(), "username", "torvalds")
    assert seed_id == "username_c7ee"
    labels = {label.split("__")[0] for _, _, label in links}
    assert len(links) == 4
    assert {"HAS_ACCOUNT", "HAS_NAME", "WORKS_AT", "LOCATED_IN"} == labels
    assert all(label.endswith("__github_username") for _, _, label in links)
    account = prov["account_5a1c"]
    # a handle match is a candidate, not the person's account
    assert (account["confidence"], account["confidence_label"]) == (0.63, "possible")
    assert account["primary_claim_id"] == "clm_1"
    assert "review_state" not in account
    for eid, p in prov.items():  # one claim per node in this run
        assert p["source_claim_ids"] == [p["primary_claim_id"]], eid
    avatars = [f for f in facts.values() if "profile_picture_url" in f]
    assert len(avatars) == 1 and "profile_picture_url" in facts["account_5a1c"]
    assert facts["account_5a1c"]["display_name"] == "Linus Torvalds"  # from HAS_NAME


def test_real_engine_run_on_the_canvas(monkeypatch):
    warned = []
    monkeypatch.setattr(
        _engine._logger.Logger,
        "warn",
        staticmethod(lambda sid, c: warned.append(c["message"])),
    )
    graph, _ = launch(
        "edith_username", Username(value="torvalds"), engine_run(), monkeypatch
    )
    assert warned == [
        "Couldn't check (not the same as not found): reddit_username: 403",
        "Couldn't check (not the same as not found): npm_username: 401",
    ]
    account = graph.nodes[("personaccount", "github.com:torvalds")]
    assert account["nodeLabel"] == "Linus Torvalds"  # the name, not a bare handle
    assert account["confidence_label"] == "possible"
    org = graph.nodes[("personorganization", "org:linux foundation")]
    place = graph.nodes[("personlocation", "place:portland, or")]
    assert (org["name"], org["nodeLabel"]) == ("Linux Foundation", "Linux Foundation")
    assert (place["place"], place["nodeLabel"]) == ("Portland, OR", "Portland, OR")
    acct = ("personaccount", "github.com:torvalds")
    assert (
        acct,
        "WORKS_AT__github_username",
        ("personorganization", "org:linux foundation"),
    ) in graph.rels
    assert (
        acct,
        "LOCATED_IN__github_username",
        ("personlocation", "place:portland, or"),
    ) in graph.rels
    assert len(graph.rels) == 4


def test_display_casing_is_kept_and_the_key_still_normalises():
    breach = _engine.build_entity(
        {"id": "b", "kind": "breach", "value": "adobe-2013", "display": "Adobe 2013"},
        {},
    )
    assert (breach.name, breach.nodeLabel, breach.nodeKey) == (
        "Adobe 2013",
        "Adobe 2013",
        "breach:adobe 2013",
    )


def test_person_entities_from_a_merge_are_drawn():
    p = _engine.build_entity(
        {
            "id": "person_42",
            "kind": "person",
            "value": "person_42",
            "display": "Ada Lovelace",
        },
        {},
    )
    assert (p.person_id, p.full_name, p.nodeKey, p.nodeLabel) == (
        "person_42",
        "Ada Lovelace",
        "person:person_42",
        "Ada Lovelace",
    )


def test_primary_claim_is_the_best_scored_of_several():
    run = engine_run()
    run["entities"].append(
        {
            "id": "email_1",
            "kind": "email",
            "value": "x@example.org",
            "display": "x@example.org",
        }
    )
    run["edges"].append(
        {
            **run["edges"][0],
            "id": "clm_9",
            "subject": "email_1",
            "score": 0.81,
            "label": "likely",
        }
    )
    _, prov, _, _ = _engine.plan(run, "username", "torvalds")
    account = prov["account_5a1c"]
    assert account["source_claim_ids"] == ["clm_1", "clm_9"]
    assert account["primary_claim_id"] == "clm_9" and account["confidence"] == 0.81


def test_categories_match_the_neighbouring_upstream_enrichers():
    from flowsint_enrichers.person_osint import (
        edith_email,
        edith_name,
        edith_phone,
        edith_username,
    )

    assert edith_username.EdithUsernameEnricher.category() == "social"
    assert edith_email.EdithEmailEnricher.category() == "Email"
    assert edith_phone.EdithPhoneEnricher.category() == "phones"
    assert edith_name.EdithNameEnricher.category() == "Individual"


def test_run_timeout_is_capped(monkeypatch):
    seen = []

    class Client:
        def __init__(self, base_url, timeout):
            seen.append(timeout.read)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {}

            return R()

    monkeypatch.setattr(_client.httpx, "AsyncClient", Client)
    for depth in (1, 3):
        asyncio.run(_client.run("x", "username", depth=depth))
    assert seen[0] <= 120 and seen[1] == _client.RUN_TIMEOUT_CAP == 120
