"""Spec 022: the repo's own config.yaml is Akshay's search. Guards the values it relies on."""

from __future__ import annotations

from pathlib import Path

from career_copilot.config import Config

REPO_CONFIG = Path(__file__).parents[2] / "config.yaml"


def test_the_personal_config_loads_with_its_search() -> None:
    config = Config.load(REPO_CONFIG)
    assert config.jobsuche.enabled is False
    assert config.leads.active and config.leads.min_fit == 60 and config.leads.max_per_run == 5
    assert config.leads.market_priority == {"NL": 0, "DE": 5, "IE": 8, "REMOTE": 3}
    assert dict(config.filters.to_filter_config().language_levels)["german"] == "A1"
    assert config.company_lists.configured() == "csv"
    assert config.targets == []
