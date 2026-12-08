"""Spec 022: German ads are dropped for someone without working German; Dutch is a tag."""

from __future__ import annotations

from career_copilot.config import FilterSpec
from career_copilot.domain.filters import (
    DUTCH_PREFERRED,
    DUTCH_REQUIRED,
    FilterConfig,
    apply_hard_filters,
    is_written_in_german,
)
from career_copilot.domain.markets import MARKETS, Market
from career_copilot.domain.models import FilterOutcome, HardFilterResult
from career_copilot.domain.normalize import to_posting
from tests.conftest import make_raw

DE, NL, IE = MARKETS["DE"], MARKETS["NL"], MARKETS["IE"]
CITIES = frozenset({"rotterdam", "amsterdam", "berlin", "dublin", "remote", ""})
NO_GERMAN = (("english", "C2"), ("german", "A1"))

GERMAN_AD = (
    "Wir suchen eine Platform Engineerin oder einen Platform Engineer für unser Team in Berlin. "
    "Du bist verantwortlich für den Betrieb unserer Kubernetes Cluster und arbeitest eng mit "
    "den Entwicklerteams zusammen. Deine Aufgaben: Aufbau und Betrieb der Infrastruktur mit "
    "Terraform, Weiterentwicklung der CI/CD Pipelines sowie Monitoring mit Prometheus und "
    "Grafana. Das bringst du mit: mehrere Jahre Erfahrung im Betrieb von Kubernetes, gute "
    "Kenntnisse in Python oder Go und Spaß an der Zusammenarbeit mit anderen Teams. Wir bieten "
    "dir ein unbefristetes Arbeitsverhältnis, flexible Arbeitszeiten und die Möglichkeit, "
    "dich bei uns weiterzuentwickeln. Bewirb dich jetzt und werde Teil von unserem Team."
)
DUTCH_AD = (
    "Wij zoeken een Platform Engineer voor ons team in Rotterdam. Je bent verantwoordelijk voor "
    "het beheer van onze Kubernetes clusters en werkt nauw samen met de ontwikkelteams. Je "
    "bouwt infrastructuur met Terraform, verbetert de CI/CD pipelines en zorgt voor monitoring "
    "met Prometheus en Grafana. Wat breng je mee: een aantal jaar ervaring met Kubernetes, "
    "goede kennis van Python en plezier in samenwerken met andere teams. Wij bieden een vast "
    "contract, flexibele werktijden en ruimte om je verder te ontwikkelen in een groeiend team "
    "dat graag van elkaar leert en die nieuwe dingen wil proberen. Solliciteer nu."
)
ENGLISH_AD = (
    "We are looking for a Platform Engineer to join our team in Amsterdam. You will run our "
    "Kubernetes clusters and work closely with the product teams that build on them. You will "
    "build infrastructure with Terraform, improve the CI/CD pipelines and own monitoring with "
    "Prometheus and Grafana. What you bring: several years of experience operating Kubernetes, "
    "good Python skills and a liking for working with other teams. We offer a permanent "
    "full-time contract, flexible hours and room to grow in a team that learns from each other."
)


def check(
    description: str,
    *markets: Market,
    location: str = "Rotterdam, Netherlands",
    languages: tuple[tuple[str, str], ...] = NO_GERMAN,
) -> HardFilterResult:
    cfg = FilterConfig(
        allowed_cities=CITIES,
        markets=markets or (DE, NL, IE),
        language_levels=languages,
        title_terms=(),
    )
    raw = make_raw(location=location, title="Platform Engineer", description=description)
    return apply_hard_filters(to_posting(raw), cfg)


def test_text_detection_tells_german_from_dutch_and_english() -> None:
    assert is_written_in_german(GERMAN_AD.lower())
    assert not is_written_in_german(DUTCH_AD.lower())
    assert not is_written_in_german(ENGLISH_AD.lower())
    assert not is_written_in_german("wir suchen dich und das team")  # too short to judge


def test_an_ad_written_in_german_is_rejected_in_any_market() -> None:
    result = check(GERMAN_AD, location="Berlin, Germany")
    assert result.outcome is FilterOutcome.REJECT
    assert "posting written in German (profile is A1)" in result.reasons
    # Not only when Germany is enabled: the rule follows the person, not the market.
    assert check(GERMAN_AD, NL).outcome is FilterOutcome.REJECT


def test_the_upstream_default_b1_keeps_the_text_rule_off() -> None:
    result = check(GERMAN_AD, location="Berlin, Germany", languages=(("german", "B1"),))
    assert not any("written in German" in r for r in result.reasons)


def test_german_ads_stay_allowed_for_someone_who_works_in_german() -> None:
    result = check(GERMAN_AD, location="Berlin, Germany", languages=(("german", "C1"),))
    assert "posting written in German" not in " ".join(result.reasons)


def test_with_no_german_level_stated_the_text_rule_is_off() -> None:
    result = check(GERMAN_AD, location="Berlin, Germany", languages=(("english", "C2"),))
    assert not any("written in German" in r for r in result.reasons)


def test_an_english_ad_demanding_german_is_rejected_for_a1() -> None:
    result = check(ENGLISH_AD + " German is required.", location="Berlin, Germany")
    assert result.outcome is FilterOutcome.REJECT
    assert any(r.startswith("requires German at B2") for r in result.reasons)


def test_dutch_required_is_kept_and_tagged() -> None:
    result = check(ENGLISH_AD + " Fluent Dutch is a must for this role.")
    assert result.outcome is FilterOutcome.PASS
    assert DUTCH_REQUIRED in result.warnings


def test_dutch_wording_in_dutch_is_tagged_too() -> None:
    result = check(ENGLISH_AD + " Uitstekende beheersing van de Nederlandse taal.")
    assert DUTCH_REQUIRED in result.warnings


def test_dutch_preferred_is_a_softer_tag() -> None:
    result = check(ENGLISH_AD + " Speaking Dutch is a plus.")
    assert result.outcome is FilterOutcome.PASS
    assert DUTCH_PREFERRED in result.warnings
    assert DUTCH_REQUIRED not in result.warnings


def test_a_dutch_written_ad_is_not_dropped() -> None:
    assert check(DUTCH_AD).outcome is not FilterOutcome.REJECT


def test_dutch_is_ignored_when_the_netherlands_is_not_a_market() -> None:
    result = check(ENGLISH_AD + " Fluent Dutch is a must.", DE, location="Berlin, Germany")
    assert DUTCH_REQUIRED not in result.warnings


def test_irish_and_dutch_places_pass_location() -> None:
    assert check(ENGLISH_AD, location="Dublin, Ireland").outcome is FilterOutcome.PASS
    assert check(ENGLISH_AD, location="Amsterdam, Netherlands").outcome is FilterOutcome.PASS


def test_config_language_levels_seed_the_filter() -> None:
    spec = FilterSpec(language_levels=[("English", "C2"), ("German", "A1")])
    assert dict(spec.to_filter_config().language_levels)["german"] == "A1"
