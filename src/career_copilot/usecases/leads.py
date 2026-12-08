"""Write the best new matches to the person's Notion tracker as leads (spec 022).

Runs after a run's digest, like the pushes of spec 020, and like them it never fails the
run: a Notion problem is logged and reported, the scores stay, and the next run tries
again. The tracker is re-read each time, so a retry never writes a row twice.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from career_copilot.adapters.notion_leads import NotionLeadSink
from career_copilot.adapters.store.sqlite_store import SqliteStore
from career_copilot.config import Config, LeadsSpec
from career_copilot.domain.filters import DUTCH_REQUIRED
from career_copilot.domain.leads import (
    Lead,
    LeadPolicy,
    SkipRule,
    choose,
    language_notes,
    lead_fit,
    market_of,
    position_for,
    seniority_asked,
)
from career_copilot.domain.markets import MARKETS, Market
from career_copilot.domain.runs import RunConfig
from career_copilot.domain.scoring import ScoredJob
from career_copilot.ports import LeadSink
from career_copilot.usecases.markets import enabled_markets
from career_copilot.usecases.notify import _matches

log = logging.getLogger(__name__)
CHANNEL = "notion_lead"


@dataclass(frozen=True, slots=True)
class LeadReport:
    reviewed: int
    added: tuple[Lead, ...]
    near_miss: Lead | None
    error: str | None = None

    def summary(self) -> str:
        if self.error:
            return f"leads: Notion failed, nothing written ({self.error})"
        lines = [f"leads: {self.reviewed} matches reviewed, {len(self.added)} added"]
        lines += [
            f"  {lead.company} | {lead.title} | {lead.location} | Fit {lead.fit}"
            for lead in self.added
        ]
        if not self.added and self.near_miss:
            miss = self.near_miss
            lines.append(
                f"  closest miss: {miss.company} | {miss.title} | Fit {miss.fit} "
                f"(match {miss.match_score}, market {miss.market or 'none'})"
            )
        return "\n".join(lines)


def policy_of(spec: LeadsSpec) -> LeadPolicy:
    return LeadPolicy(
        priority=dict(spec.market_priority),
        dutch_required_penalty=spec.dutch_required_penalty,
        min_fit=spec.min_fit,
        max_per_run=spec.max_per_run,
        skip=tuple(SkipRule(company=s.company, position=s.position) for s in spec.skip),
    )


def by_priority(markets: Sequence[Market], policy: LeadPolicy) -> tuple[Market, ...]:
    """Enabled markets, best priority first; markets with no priority entry go last."""
    worst = max(policy.priority.values(), default=0) + 1
    return tuple(sorted(markets, key=lambda m: policy.priority.get(m.code, worst)))


def to_lead(match: ScoredJob, markets: Sequence[Market], policy: LeadPolicy) -> Lead:
    job, posting = match.job, match.job.posting
    market = market_of(posting.location, markets)
    remote = bool(posting.remote) or "remote" in posting.location.lower()
    return Lead(
        job_id=job.id,
        company=posting.company,
        title=posting.title,
        positions=(position_for(posting.title),),
        fit=lead_fit(
            match.score.score, market, remote, DUTCH_REQUIRED in job.filter_warnings, policy
        ),
        match_score=match.score.score,
        url=posting.canonical_url,
        location=posting.location,
        market=market,
        remote=remote,
        source=posting.source,
        posted_at=posting.posted_at,
        why=match.score.reasons,
        gaps=match.score.gaps,
        language_notes=language_notes(job.filter_warnings),
        seniority=seniority_asked(posting.title, posting.description),
    )


def push_leads(
    matches: Sequence[ScoredJob],
    sink: LeadSink,
    markets: Sequence[Market],
    policy: LeadPolicy,
    already_sent: set[int],
    mark_sent: Callable[[int], None],
    dry_run: bool = False,
) -> LeadReport:
    """Turns matches into leads, drops ones already sent or already in the tracker, and
    adds the best. `dry_run` reads the tracker but writes nothing."""
    ordered = by_priority(markets, policy)
    candidates = [to_lead(m, ordered, policy) for m in matches if m.job.id not in already_sent]
    try:
        rows = sink.existing()
    except Exception as error:  # a user-facing message, never a secret
        return LeadReport(len(candidates), (), None, str(error))
    chosen, near_miss = choose(candidates, rows, policy)
    added: list[Lead] = []
    for lead in chosen:
        if dry_run:
            added.append(lead)
            continue
        try:
            sink.add(lead)
        except Exception as error:
            return LeadReport(len(candidates), tuple(added), near_miss, str(error))
        mark_sent(lead.job_id)
        added.append(lead)
    return LeadReport(len(candidates), tuple(added), near_miss)


def leads_after_run(
    config: Config,
    store: SqliteStore,
    frozen: RunConfig,
    now: Callable[[], datetime],
    sink: LeadSink | None = None,
    dry_run: bool = False,
) -> LeadReport | None:
    """The pipeline's hook. None when leads are switched off."""
    spec = config.leads
    if not spec.active:
        return None
    sink = sink or NotionLeadSink(spec.database_id)
    markets = enabled_markets(store)
    # A market that has a priority but is not enabled still names places correctly.
    known = {m.code for m in markets}
    markets = (
        *markets,
        *(MARKETS[c] for c in spec.market_priority if c in MARKETS and c not in known),
    )
    report = push_leads(
        _matches(config, store, frozen),
        sink,
        markets,
        policy_of(spec),
        store.notified_job_ids(CHANNEL),
        lambda job_id: store.mark_notified(job_id, CHANNEL, now()),
        dry_run=dry_run,
    )
    log.info("%s", report.summary())
    return report
