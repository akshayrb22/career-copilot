"""Spec 022: leads for the person's own Notion tracker."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx

from career_copilot.adapters.notion_leads import NotionLeadSink, blocks, properties
from career_copilot.domain.filters import DUTCH_REQUIRED
from career_copilot.domain.leads import (
    Lead,
    LeadPolicy,
    SkipRule,
    TrackerRow,
    choose,
    company_key,
    is_duplicate,
    lead_fit,
    market_of,
    position_for,
    same_company,
    seniority_asked,
    url_key,
)
from career_copilot.domain.markets import MARKETS
from career_copilot.domain.models import FilterOutcome, JobStatus, ScoreStage, StoredJob
from career_copilot.domain.normalize import to_posting
from career_copilot.domain.scoring import RUBRIC_VERSION, Score, ScoredJob, ScoreVerdict
from career_copilot.usecases.leads import push_leads
from tests.conftest import make_raw

NOW = datetime(2026, 12, 8, 16, 0, tzinfo=UTC)
POLICY = LeadPolicy(
    priority={"NL": 0, "DE": 5, "IE": 8, "REMOTE": 3},
    skip=(SkipRule("Allseas", "Platform Engineer"), SkipRule("TomTom")),
)
MARKETS_BY_PRIORITY = (MARKETS["NL"], MARKETS["DE"], MARKETS["IE"])


def lead(**overrides: Any) -> Lead:
    base: dict[str, Any] = {
        "job_id": 1,
        "company": "Acme B.V.",
        "title": "Platform Engineer",
        "positions": ("Platform Engineer",),
        "fit": 75,
        "match_score": 75,
        "url": "https://boards.greenhouse.io/acme/jobs/1",
        "location": "Rotterdam, Netherlands",
        "market": "NL",
        "remote": False,
        "source": "greenhouse",
    }
    base.update(overrides)
    return Lead(**base)


# --- Fit -----------------------------------------------------------------------------


def test_fit_follows_country_priority() -> None:
    assert lead_fit(80, "NL", False, False, POLICY) == 80
    assert lead_fit(80, "DE", False, False, POLICY) == 75
    assert lead_fit(80, "IE", False, False, POLICY) == 72
    assert lead_fit(80, None, True, False, POLICY) == 77
    # Outside every market and not remote: the worst penalty on the list.
    assert lead_fit(80, None, False, False, POLICY) == 72


def test_dutch_required_costs_fifteen_and_fit_is_clamped() -> None:
    assert lead_fit(80, "NL", False, True, POLICY) == 65
    assert lead_fit(10, "IE", False, True, POLICY) == 0
    assert lead_fit(120, "NL", False, False, POLICY) == 100


def test_market_is_read_from_city_or_country_in_priority_order() -> None:
    assert market_of("Rotterdam", MARKETS_BY_PRIORITY) == "NL"
    assert market_of("Dublin, Ireland", MARKETS_BY_PRIORITY) == "IE"
    assert market_of("Berlin; Amsterdam", MARKETS_BY_PRIORITY) == "NL"
    assert market_of("Remote", MARKETS_BY_PRIORITY) is None
    # A city word inside another word is not that city.
    assert market_of("Corkscrew Lane, London", MARKETS_BY_PRIORITY) is None


# --- tracker fields ------------------------------------------------------------------


def test_titles_map_to_the_trackers_position_options() -> None:
    assert position_for("Site Reliability Engineer") == "SRE"
    assert position_for("Senior SRE (Kubernetes)") == "SRE"
    assert position_for("MLOps Engineer") == "MLOps Engineer"
    assert position_for("ML Platform Engineer") == "Machine Learning Platform Engineer"
    assert position_for("AI Platform Engineer") == "AI Platform Engineer"
    assert position_for("AI Infrastructure Engineer") == "AI Infrastructure Systems Engineer"
    assert position_for("DevOps Engineer") == "DevOps Engineer"
    assert position_for("Platform Engineer, Developer Experience") == "Platform Engineer"
    assert position_for("Cloud Engineer Azure") == "Cloud Infra Engineer"
    assert position_for("Kubernetes Engineer") == "Platform Engineer"


def test_seniority_reads_title_level_and_most_years() -> None:
    assert seniority_asked("Senior Platform Engineer", "3+ years of X, 5 years of Y") == (
        "Senior, 5+ years"
    )
    assert seniority_asked("Platform Engineer", "nothing") == "not stated"
    assert seniority_asked("Sr. DevOps Engineer", "") == "Senior"


# --- dedupe --------------------------------------------------------------------------


def test_company_and_url_keys_ignore_noise() -> None:
    assert company_key("Acme B.V.") == company_key("acme") == company_key("ACME GmbH")
    assert company_key("Cusp.ai") == company_key("CuspAI")
    assert company_key("bol.com") == company_key("Bol")
    assert same_company("Funda SRE (2nd Application)", "Funda")
    assert same_company("PicNic BV", "Picnic")
    assert not same_company("Albert Heijn", "Adyen")
    assert url_key("https://x.io/jobs/1/?utm_source=li") == url_key("http://X.io/jobs/1")


def test_duplicate_by_url_or_company_and_role() -> None:
    same_url = TrackerRow("Other", ("SRE",), "https://boards.greenhouse.io/acme/jobs/1?x=1", "")
    same_role = TrackerRow("ACME", ("Platform Engineer",), "", "9. Rejected")
    other_role = TrackerRow("Acme", ("SRE",), "", "2. Applied 🙂")
    unfiled = TrackerRow("Acme", (), "", "Lead")
    assert is_duplicate(lead(), [same_url], ())
    assert is_duplicate(lead(), [same_role], ())
    assert not is_duplicate(lead(), [other_role], ())
    assert is_duplicate(lead(), [unfiled], ())


def test_skip_rules_by_company_or_company_and_role() -> None:
    assert is_duplicate(lead(company="Allseas"), [], POLICY.skip)
    assert not is_duplicate(lead(company="Allseas", positions=("SRE",)), [], POLICY.skip)
    assert is_duplicate(lead(company="TomTom", positions=("SRE",)), [], POLICY.skip)


def test_choose_caps_dedupes_and_names_the_near_miss() -> None:
    candidates = [
        lead(job_id=i, company=f"C{i}", fit=90 - i, url=f"https://x/{i}") for i in range(8)
    ]
    candidates.append(lead(job_id=50, company="C0", fit=95, url="https://y/50"))  # same role
    candidates.append(lead(job_id=60, company="Low", fit=40, url="https://x/60"))
    chosen, miss = choose(candidates, [], POLICY)
    assert [c.job_id for c in chosen] == [50, 1, 2, 3, 4]
    assert miss is not None and miss.job_id == 60


def test_zero_is_a_valid_result() -> None:
    chosen, miss = choose([lead(fit=59)], [], POLICY)
    assert chosen == () and miss is not None


# --- adapter -------------------------------------------------------------------------


def test_properties_are_exactly_the_five_tracker_columns() -> None:
    props = properties(lead())
    assert set(props) == {"Company", "Position", "Stage", "Fit", "Posting URL"}
    assert props["Stage"] == {"select": {"name": "Lead"}}
    assert props["Position"] == {"multi_select": [{"name": "Platform Engineer"}]}
    headings = [
        b["heading_3"]["rich_text"][0]["text"]["content"]
        for b in blocks(lead())
        if b["type"] == "heading_3"
    ]
    assert headings == ["Posting", "Why it fits", "Gaps that will hurt", "Language"]


def _page(company: str, positions: list[str], url: str | None, stage: str) -> dict[str, Any]:
    return {
        "id": company,
        "properties": {
            "Company": {"type": "title", "title": [{"plain_text": company}]},
            "Position": {"type": "multi_select", "multi_select": [{"name": p} for p in positions]},
            "Posting URL": {"type": "url", "url": url},
            "Stage": {"type": "select", "select": {"name": stage} if stage else None},
        },
    }


def test_adapter_paginates_reads_and_only_ever_posts_pages() -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        calls.append((request.method, request.url.path, body))
        if request.url.path.endswith("/query"):
            if "start_cursor" not in body:
                return httpx.Response(
                    200,
                    json={
                        "results": [_page("Picnic", ["SRE"], None, "Lead")],
                        "has_more": True,
                        "next_cursor": "c2",
                    },
                )
            return httpx.Response(
                200, json={"results": [_page("Funda", [], "https://f/1", "")], "has_more": False}
            )
        return httpx.Response(200, json={"id": "new", "url": "https://notion.so/new"})

    sink = NotionLeadSink(
        "5120ad1b-1f91-4cf5-89dd-ed87a0a75d03",
        api_key="k",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    rows = sink.existing()
    assert [r.company for r in rows] == ["Picnic", "Funda"]
    assert rows[0].positions == ("SRE",) and rows[0].stage == "Lead"
    assert rows[1].stage == "" and rows[1].url == "https://f/1"
    assert sink.add(lead()) == "https://notion.so/new"
    assert {(m, p) for m, p, _ in calls} == {
        ("POST", "/v1/databases/5120ad1b1f914cf589dded87a0a75d03/query"),
        ("POST", "/v1/pages"),
    }
    assert calls[-1][2]["parent"] == {"database_id": "5120ad1b1f914cf589dded87a0a75d03"}


def test_adapter_names_a_missing_share() -> None:
    sink = NotionLeadSink(
        "db",
        api_key="k",
        client=httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(404, json={"message": "nope"}))
        ),
    )
    try:
        sink.existing()
    except Exception as error:
        assert "Connections" in str(error)
    else:
        raise AssertionError("expected a NotionError")


# --- use case ------------------------------------------------------------------------


def scored(
    job_id: int, score: int, location: str, company: str, warnings: tuple[str, ...] = ()
) -> ScoredJob:
    posting = to_posting(
        make_raw(
            source_job_id=str(job_id),
            location=location,
            company=company,
            title="Platform Engineer",
            url=f"https://boards.greenhouse.io/x/jobs/{job_id}",
        )
    )
    job = StoredJob(job_id, posting, FilterOutcome.PASS, (), warnings, JobStatus.ACTIVE, NOW, NOW)
    return ScoredJob(
        job,
        Score(
            job_id,
            ScoreStage.MATCH,
            score,
            ScoreVerdict.STRONG,
            RUBRIC_VERSION,
            "fake",
            "p",
            "c",
            reasons=("Kubernetes ops",),
            gaps=("No Helm",),
        ),
    )


class FakeSink:
    def __init__(self, rows: list[TrackerRow], fail: bool = False) -> None:
        self.rows, self.fail, self.added = rows, fail, []  # type: ignore[var-annotated]

    def existing(self) -> list[TrackerRow]:
        if self.fail:
            raise RuntimeError("Notion unreachable (ConnectError)")
        return self.rows

    def add(self, lead: Lead) -> str:
        self.added.append(lead)
        self.rows.append(TrackerRow(lead.company, lead.positions, lead.url, "Lead"))
        return "https://notion.so/x"


def test_push_writes_best_fit_first_and_a_rerun_writes_nothing() -> None:
    matches = [
        scored(1, 80, "Berlin, Germany", "Alpha"),
        scored(2, 78, "Amsterdam, Netherlands", "Beta"),
        scored(3, 85, "Rotterdam", "Gamma", (DUTCH_REQUIRED,)),
        scored(4, 50, "Dublin, Ireland", "Delta"),
    ]
    sink, sent = FakeSink([]), set[int]()
    report = push_leads(matches, sink, MARKETS_BY_PRIORITY, POLICY, sent, sent.add)
    assert [(lead.company, lead.fit) for lead in report.added] == [
        ("Beta", 78),
        ("Alpha", 75),
        ("Gamma", 70),
    ]
    assert report.added[2].language_notes == (DUTCH_REQUIRED,)
    again = push_leads(matches, sink, MARKETS_BY_PRIORITY, POLICY, sent, sent.add)
    assert again.added == () and len(sink.added) == 3


def test_dry_run_and_a_notion_failure_write_nothing() -> None:
    matches = [scored(1, 80, "Rotterdam", "Alpha")]
    sink, sent = FakeSink([]), set[int]()
    dry = push_leads(matches, sink, MARKETS_BY_PRIORITY, POLICY, sent, sent.add, dry_run=True)
    assert len(dry.added) == 1 and sink.added == [] and sent == set()
    broken = push_leads(
        matches, FakeSink([], fail=True), MARKETS_BY_PRIORITY, POLICY, sent, sent.add
    )
    assert broken.error == "Notion unreachable (ConnectError)" and broken.added == ()
    assert "nothing written" in broken.summary()


def test_summary_names_the_near_miss_when_nothing_qualifies() -> None:
    report = push_leads(
        [scored(1, 55, "Dublin", "Delta")],
        FakeSink([]),
        MARKETS_BY_PRIORITY,
        POLICY,
        set(),
        lambda _: None,
    )
    assert report.added == ()
    assert "closest miss: Delta" in report.summary()


def test_already_tracked_company_role_is_not_written() -> None:
    sink = FakeSink([TrackerRow("Alpha", ("Platform Engineer",), "", "9. Rejected")])
    report = push_leads(
        [scored(1, 90, "Rotterdam", "Alpha")],
        sink,
        MARKETS_BY_PRIORITY,
        POLICY,
        set(),
        lambda _: None,
    )
    assert report.added == ()
