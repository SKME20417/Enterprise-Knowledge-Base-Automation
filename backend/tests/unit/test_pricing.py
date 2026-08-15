"""Cost arithmetic.

Money is Decimal end to end. Float accumulation drifts, and it drifts in
whichever direction is hardest to explain to whoever is reading the invoice.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.clients.pricing import (
    PRICING,
    PRICING_VERSION,
    UNUSABLE_MODELS,
    estimate_cost,
    is_premium,
    is_priced,
)


def test_pricing_version_is_set() -> None:
    assert PRICING_VERSION


def test_cost_is_decimal_never_float() -> None:
    cost = estimate_cost("gpt-4.1", 1_000_000, 1_000_000)
    assert isinstance(cost, Decimal)
    # $2.00/M in + $8.00/M out
    assert cost == Decimal("10.000000")


def test_cost_scales_linearly() -> None:
    assert estimate_cost("gpt-4.1-nano", 500_000, 0) == Decimal("0.050000")
    assert estimate_cost("gpt-4.1-nano", 0, 500_000) == Decimal("0.200000")


def test_embedding_output_tokens_cost_nothing() -> None:
    assert estimate_cost("text-embedding-3-small", 1_000_000, 999) == Decimal("0.020000")


def test_zero_tokens_costs_zero() -> None:
    assert estimate_cost("gpt-4.1", 0, 0) == Decimal("0.000000")


def test_unknown_model_costs_zero_rather_than_raising() -> None:
    """A pricing gap must never fail a user's request; startup warns instead."""
    assert estimate_cost("model-we-have-never-seen", 1000, 1000) == Decimal("0.000000")
    assert is_priced("model-we-have-never-seen") is False


def test_result_is_quantised_to_six_places() -> None:
    assert estimate_cost("text-embedding-3-small", 1, 0).as_tuple().exponent == -6


@pytest.mark.parametrize("model", ["gpt-4.1", "gemini-3.1-pro"])
def test_premium_models_flagged(model: str) -> None:
    assert is_premium(model) is True


@pytest.mark.parametrize("model", ["gpt-4.1-mini", "gpt-4.1-nano", "text-embedding-3-small"])
def test_fallback_targets_are_not_premium(model: str) -> None:
    """The fallback chain exists to escape wallet gating.

    If a fallback target were itself premium, an empty wallet would take out
    the primary and its replacement together.
    """
    assert is_premium(model) is False


def test_routing_and_fallback_models_are_all_priced() -> None:
    from app.core.config import Settings

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    for model in [*settings.configured_chat_models, settings.euri_embedding_model]:
        assert is_priced(model), f"{model} is routed to but has no price"


def test_known_unusable_models_are_documented_with_a_reason() -> None:
    assert "gemini-embedding-2-preview" in UNUSABLE_MODELS
    assert "gemini-embedding-001" in UNUSABLE_MODELS
    for reason in UNUSABLE_MODELS.values():
        assert len(reason) > 20


def test_no_negative_prices() -> None:
    for model, price in PRICING.items():
        assert price.input_per_million >= 0, model
        assert price.output_per_million >= 0, model
