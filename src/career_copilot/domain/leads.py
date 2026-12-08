"""Leads for the person's own Notion tracker (spec 022). Pure, no I/O.

A lead is a scored job turned into one row of the tracker: a Fit that folds in the country
priority and a Dutch demand, the tracker's own Position option, and a page body. Choosing
which leads to write, and refusing duplicates of rows already there, also lives here.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit

from career_copilot.domain.filters import DUTCH_PREFERRED, DUTCH_REQUIRED
from career_copilot.domain.markets import Market

REMOTE = "REMOTE"

# The tracker's Position options, in the order a title is tested against them: the most
# specific phrase wins, so "ML Platform Engineer" is not filed as plain Platform Engineer.
POSITION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SRE", re.compile(r"\bsite\s+reliability\b|\bsre\b")),
    ("MLOps Engineer", re.compile(r"\bml\s*ops\b|\bmlops\b")),
    (
        "Machine Learning Platform Engineer",
        re.compile(r"\b(?:machine\s+learning|ml)\s+(?:platform|infrastructure)\b"),
    ),
    ("AI Infrastructure Systems Engineer", re.compile(r"\bai\s+infra(?:structure)?\b")),
    ("AI Platform Engineer", re.compile(r"\bai\s+platform\b")),
    ("DevOps Engineer", re.compile(r"\bdev\s*ops\b")),
    ("Platform Engineer", re.compile(r"\bplatform\b")),
    ("Cloud Infra Engineer", re.compile(r"\bcloud\b|\binfra(?:structure)?\b")),
)
DEFAULT_POSITION = "Platform Engineer"

_COMPANY_SUFFIX = re.compile(
    r"[,.]?\s+(?:b\.?v\.?|n\.?v\.?|gmbh|ag|se|ltd\.?|limited|inc\.?|plc|llc|holding)$"
)
_YEARS = re.compile(r"\b(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years|yrs|jaar)\b")
_SENIORITY = re.compile(r"\b(junior|medior|mid|senior|sr\.?|staff|lead|principal)\b")


@dataclass(frozen=True, slots=True)
class Lead:
    """One row to add. `fit` is already adjusted for country and language."""

    job_id: int
    company: str
    title: str
    positions: tuple[str, ...]
    fit: int
    match_score: int
    url: str
    location: str
    market: str | None
    remote: bool
    source: str
    posted_at: datetime | None = None
    why: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    language_notes: tuple[str, ...] = ()
    seniority: str = ""


@dataclass(frozen=True, slots=True)
class TrackerRow:
    """What the tracker already holds, as far as dedupe needs it."""

    company: str
    positions: tuple[str, ...]
    url: str
    stage: str


@dataclass(frozen=True, slots=True)
class SkipRule:
    """A company, and optionally one Position, never to be proposed again."""

    company: str
    position: str | None = None


@dataclass(frozen=True, slots=True)
class LeadPolicy:
    priority: Mapping[str, int] = field(
        default_factory=lambda: {"NL": 0, "DE": 5, "IE": 8, REMOTE: 3}
    )
    dutch_required_penalty: int = 15
    min_fit: int = 60
    max_per_run: int = 5
    skip: tuple[SkipRule, ...] = ()


# --- country -------------------------------------------------------------------------


def market_of(location: str, markets: Sequence[Market]) -> str | None:
    """The best-priority market the location names, by country word or city; None if none.

    Markets are tried in the order given, which the caller sorts by priority, so a posting
    open in Amsterdam and Berlin counts as Amsterdam."""
    low = location.lower()
    for market in markets:
        words = (*market.country_words, *market.cities)
        if any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low) for w in words if w):
            return market.code
    return None


def lead_fit(
    match_score: int,
    market: str | None,
    remote: bool,
    dutch_required: bool,
    policy: LeadPolicy,
) -> int:
    """Match score minus the country penalty and any Dutch penalty, clamped to 0..100.

    A remote role with no market of its own takes the REMOTE penalty; a job in no market and
    not remote takes the worst penalty on the list, since the filters let it through only
    as a warning."""
    if market is not None:
        penalty = policy.priority.get(market, max(policy.priority.values(), default=0))
    elif remote:
        penalty = policy.priority.get(REMOTE, 0)
    else:
        penalty = max(policy.priority.values(), default=0)
    if dutch_required:
        penalty += policy.dutch_required_penalty
    return max(0, min(100, match_score - penalty))


# --- tracker fields ------------------------------------------------------------------


def position_for(title: str) -> str:
    """The tracker's Position option closest to a job title."""
    low = title.lower()
    for option, pattern in POSITION_RULES:
        if pattern.search(low):
            return option
    return DEFAULT_POSITION


def language_notes(warnings: Sequence[str]) -> tuple[str, ...]:
    keep = (DUTCH_REQUIRED, DUTCH_PREFERRED, "German preferred but not required")
    return tuple(w for w in warnings if w in keep or w.startswith("requires German"))


def seniority_asked(title: str, description: str) -> str:
    """The title's level word and the most years the ad names, e.g. "Senior, 5+ years"."""
    parts: list[str] = []
    level = _SENIORITY.search(title.lower())
    if level:
        parts.append(level.group(1).rstrip(".").replace("sr", "senior").capitalize())
    years = [int(y) for y in _YEARS.findall(description.lower()) if 0 < int(y) <= 15]
    if years:
        parts.append(f"{max(years)}+ years")
    return ", ".join(parts) or "not stated"


# --- dedupe --------------------------------------------------------------------------


def company_key(name: str) -> str:
    """Letters and digits only, with legal and .com or country suffixes dropped.

    "PicNic BV" and "Picnic" share a key, as do "Cusp.ai" and "CuspAI"."""
    low = re.sub(r"\s+", " ", name.strip().lower())
    low = _COMPANY_SUFFIX.sub("", low).strip()
    low = re.sub(r"\.(?:com|nl|de|ie)$", "", low)
    return re.sub(r"[^a-z0-9]", "", low)


def _company_keys(name: str) -> set[str]:
    """The whole name and its first word. Tracker rows often carry notes after the name
    ("Funda SRE (2nd Application)"); erring toward a match only ever skips a lead."""
    keys = {company_key(name)}
    first = name.strip().split(" ", 1)[0]
    if first:
        keys.add(company_key(first))
    return keys - {""}


def same_company(a: str, b: str) -> bool:
    return bool(_company_keys(a) & _company_keys(b))


def url_key(url: str) -> str:
    """Scheme, query and fragment dropped, trailing slash removed: tracking parameters on
    the same posting must still match."""
    if not url:
        return ""
    parts = urlsplit(url.strip())
    return urlunsplit(("", parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def is_duplicate(lead: Lead, rows: Sequence[TrackerRow], skip: Sequence[SkipRule]) -> bool:
    """True when the tracker already has this posting, or this company for the same role.

    Same company with a row that has no Position counts as the same role: an empty Position
    is a row the person has not filed yet, and a second row would only add noise."""
    for rule in skip:
        if same_company(rule.company, lead.company) and (
            rule.position is None or rule.position in lead.positions
        ):
            return True
    url = url_key(lead.url)
    for row in rows:
        if url and url_key(row.url) == url:
            return True
        if same_company(row.company, lead.company) and (
            not row.positions or set(row.positions) & set(lead.positions)
        ):
            return True
    return False


def choose(
    candidates: Sequence[Lead], rows: Sequence[TrackerRow], policy: LeadPolicy
) -> tuple[tuple[Lead, ...], Lead | None]:
    """The leads to write, best Fit first, and the best one that missed the bar.

    Also dedupes within the batch, so two boards listing one role write one row."""
    ordered = sorted(candidates, key=lambda lead: (-lead.fit, -lead.match_score, lead.job_id))
    chosen: list[Lead] = []
    near_miss: Lead | None = None
    for lead in ordered:
        taken = [
            TrackerRow(company=c.company, positions=c.positions, url=c.url, stage="Lead")
            for c in chosen
        ]
        if is_duplicate(lead, (*rows, *taken), policy.skip):
            continue
        if lead.fit < policy.min_fit:
            near_miss = near_miss or lead
            continue
        if len(chosen) < policy.max_per_run:
            chosen.append(lead)
    return tuple(chosen), near_miss


# --- page body -----------------------------------------------------------------------


def body_sections(lead: Lead) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """(heading, lines) pairs for the page. The adapter turns them into Notion blocks."""
    where = lead.location or "not stated"
    if lead.remote:
        where += " (remote possible)"
    facts = (
        f"Title: {lead.title}",
        f"Location: {where}",
        f"Source: {lead.source} (ATS board)",
        f"Posted: {lead.posted_at.date().isoformat() if lead.posted_at else 'unknown'}",
        f"Match score {lead.match_score}, Fit {lead.fit} after country and language",
        f"Seniority asked: {lead.seniority or 'not stated'}",
    )
    return (
        ("Posting", facts),
        ("Why it fits", lead.why[:3] or ("No reasons recorded by the match model.",)),
        ("Gaps that will hurt", lead.gaps[:3] or ("None recorded by the match model.",)),
        ("Language", lead.language_notes or ("No language demand found beyond English.",)),
    )
