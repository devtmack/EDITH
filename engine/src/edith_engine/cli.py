"""Run one expansion from the terminal.

    python -m edith_engine.cli +16502530000
    python -m edith_engine.cli someone@example.com --depth 2 --budget 200

This is the loop the UI drives: seed -> expand -> evidence, printed as an
indented graph so the reasoning is visible without a frontend.
"""

from __future__ import annotations

import argparse
import asyncio
import os

from .profiles import build_profile
from .seeds import detect
from .runner import RunConfig, Runner
from .sources.github import GitHubEmailSource, GitHubUsernameSource
from .sources.github_name import GitHubNameSource
from .sources.email_checks import EmailChecksSource
from .sources.email_guess import EmailGuessSource
from .sources.holehe import HoleheSource
from .sources.leads import EmailLeadsSource, NameLeadsSource
from .sources.maigret import MaigretSource
from .sources.gravatar import GravatarSource
from .sources.pgp import OpenPgpKeysSource, ProtonKeysSource, UbuntuKeysSource
from .sources.people_search import PeopleSearchSource
from .sources.phonenumber import PhoneNumberSource
from .sources.twilio import TwilioLookupSource
from .sources.username_sweep import (
    BitbucketSource,
    CratesIoSource,
    DevToSource,
    DockerHubSource,
    GitLabSource,
    HackerNewsSource,
    KeybaseSource,
    NpmSource,
    RedditSource,
)
from .sources.website import WebsiteSource
from .sources.xposedornot import XposedOrNotSource
from .store.sqlite import SqliteStore


def default_sources():
    """Every source. Paid ones stay off until their keys are set. Grows as sources land."""
    return [
        GravatarSource(),
        PhoneNumberSource(),
        PeopleSearchSource(),
        TwilioLookupSource(),  # paid: off until its keys are set
        GitHubEmailSource(),
        GitHubUsernameSource(),
        GitHubNameSource(),
        GitLabSource(),
        RedditSource(),
        HackerNewsSource(),
        NpmSource(),
        DevToSource(),
        KeybaseSource(),
        DockerHubSource(),
        CratesIoSource(),
        BitbucketSource(),
        XposedOrNotSource(),
        OpenPgpKeysSource(),
        ProtonKeysSource(),
        UbuntuKeysSource(),
        WebsiteSource(),
        NameLeadsSource(),
        EmailLeadsSource(),
        HoleheSource(),
        EmailChecksSource(),
        EmailGuessSource(),
        MaigretSource(),
    ]


def render(store, report) -> str:
    lines = [
        f"run {report.run_id}  seed {report.seed_id}",
        f"status {report.status}{(' — ' + report.reason) if report.reason else ''}"
        f"  |  {report.entities} entities, {report.claims} claims,"
        f" {report.requests} requests, {report.elapsed}s",
    ]
    for err in report.errors:
        lines.append(f"  ! {err}")
    for gap in report.incomplete:
        lines.append(f"  ? couldn't check {gap}")

    profile = build_profile(store, report.seed_id)
    card = profile.card()
    lines.append("\n-- card --")
    for field in ("name", "picture", "location", "employer", "school"):
        item = card[field]
        lines.append(f"  {field:<9} {item.value}  ({item.score:.2f}, {item.label})" if item else f"  {field:<9} -")

    if report.timings:
        slow = sorted(report.timings.items(), key=lambda kv: -kv[1])[:3]
        lines.append("\n-- slowest sources --")
        for name, seconds in slow:
            lines.append(f"  {name:<20} {seconds:.2f}s")

    if report.suggestions:
        lines.append("\n-- suggested next searches (not evidence) --")
        for s in report.suggestions[:12]:
            lines.append(f"  {s.get('kind')}: {s.get('value')}  ({s.get('reason', '')})")

    entities = {e.id: e for e in store.all_entities()}
    for entity in entities.values():
        lines.append(f"\n[{entity.kind.value}] {entity.display or entity.value}")
        for claim in store.claims_for(entity.id):
            if claim.object_id and claim.object_id in entities:
                target = entities[claim.object_id]
                shown = f"[{target.kind.value}] {target.display or target.value}"
            else:
                shown = repr(claim.value)
            score = store.assess(claim.subject_id, claim.predicate.value, claim.target).score
            mark = {"yes": "✓", "no": "✗", "maybe": "?"}.get(claim.status.value, " ")
            lines.append(
                f"  {mark} {claim.predicate.value:<16} {shown}  {score:.2f}  ({claim.source.id})"
            )
    return "\n".join(lines)


async def main_async(args: argparse.Namespace) -> int:
    if args.deep:
        # "Everything": the wide username sweep. Registration checks are already on.
        os.environ["EDITH_MAIGRET"] = "1"
    seed = detect(args.query)
    store = SqliteStore(args.db)
    if args.yes:
        # Demo of the human loop: confirm the first claim that introduces a new entity.
        pass
    runner = Runner(
        store,
        default_sources(),
        config=RunConfig(
            max_depth=args.depth,
            max_requests=args.budget,
            min_expand_score=args.threshold,
            use_cache=not args.fresh,
        ),
        env=dict(os.environ),
    )
    report = await runner.run(seed)
    print(render(store, report))
    store.close()
    return 0 if report.status == "complete" else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="edith", description="Run one EDITH expansion.")
    parser.add_argument("query", help="username, email, phone number or full name")
    parser.add_argument("--depth", type=int, default=2)
    parser.add_argument("--budget", type=int, default=200, help="max outbound requests")
    parser.add_argument("--threshold", type=float, default=0.55, help="min score to expand")
    parser.add_argument("--db", default=":memory:")
    parser.add_argument("--fresh", action="store_true", help="ignore cached source results")
    parser.add_argument("--deep", action="store_true", help="also run the slow Maigret username sweep")
    parser.add_argument("--yes", action="store_true", help="(reserved) confirm as you go")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
