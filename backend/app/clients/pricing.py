"""Versioned model pricing.

Seeded from `GET /models` on the Euri gateway, then **committed**. Cost is never
computed from a live lookup: when prices change, historical `request_usage` rows
must keep the basis they were written with, or past bills stop being explainable.

Refreshing this table is a deliberate, reviewed commit — bump `PRICING_VERSION`
and leave prior rows pointing at the old version.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

#: Bump on every price change. Recorded on each `request_usage` row.
PRICING_VERSION = "2026-08-15"

_MILLION = Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """USD per million tokens, as published by the gateway."""

    input_per_million: Decimal
    output_per_million: Decimal
    #: Premium models are wallet-gated and can start returning 403 without notice.
    premium: bool = False


def _p(inp: str, out: str, *, premium: bool = False) -> ModelPrice:
    return ModelPrice(Decimal(inp), Decimal(out), premium)


# Verified against GET /models on 2026-08-15.
PRICING: dict[str, ModelPrice] = {
    # ---- chat, non-premium (wallet-independent; safe fallback targets) ----
    "gpt-4.1-nano": _p("0.10", "0.40"),
    "gpt-4.1-mini": _p("0.40", "1.60"),
    "llama-3.1-8b-instant": _p("0.05", "0.08"),
    "llama-3.3-70b-versatile": _p("0.59", "0.79"),
    "llama-4-scout-17b-16e-instruct": _p("0.11", "0.34"),
    "llama-guard-4-12b": _p("0.20", "0.20"),
    "openai/gpt-oss-20b": _p("0.075", "0.30"),
    "openai/gpt-oss-120b": _p("0.15", "0.60"),
    "qwen/qwen3-32b": _p("0.29", "0.59"),
    "groq/compound": _p("0.59", "0.79"),
    "groq/compound-mini": _p("0.20", "0.34"),
    # ---- chat, premium (wallet-gated) ----
    "gpt-4.1": _p("2.00", "8.00", premium=True),
    "gpt-5.4-mini": _p("0.75", "4.50", premium=True),
    "gpt-5.4-nano": _p("0.20", "1.25", premium=True),
    "o4-mini": _p("1.10", "4.40", premium=True),
    "gemini-3-flash": _p("0.15", "0.60", premium=True),
    "gemini-3.1-flash-lite": _p("0.10", "0.40", premium=True),
    "gemini-3.1-pro": _p("1.25", "10.00", premium=True),
    # ---- embeddings ----
    "text-embedding-3-small": _p("0.02", "0"),
    "text-embedding-3-large": _p("0.13", "0"),
    "text-embedding-ada-002": _p("0.10", "0"),
    # Present for completeness. Not usable: 403 on our account, and its usage
    # reporting is a flat 500 tokens regardless of input, so cost per query
    # would be unattributable. See docs/euri-gateway.md §3.
    "gemini-embedding-2-preview": _p("0.20", "0", premium=True),
}

#: Models rejected for production use, with the reason. Consulted at startup so
#: a well-meaning config change cannot quietly reintroduce one.
UNUSABLE_MODELS: dict[str, str] = {
    "gemini-embedding-2-preview": (
        "Returns 403 (premium, wallet-gated) and reports a flat 500 tokens for "
        "any input, making per-query cost attribution impossible."
    ),
    "gemini-embedding-001": (
        "Reports a flat 500 tokens regardless of input size, making per-query "
        "cost attribution impossible."
    ),
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    """USD cost for one model call, quantised to 6 decimal places.

    Unknown models cost 0 rather than raising: a pricing gap must not fail a
    user's request. It is surfaced by `is_priced()` at startup instead.
    """
    price = PRICING.get(model)
    if price is None:
        return Decimal("0.000000")
    total = (Decimal(input_tokens) / _MILLION) * price.input_per_million + (
        Decimal(output_tokens) / _MILLION
    ) * price.output_per_million
    return total.quantize(Decimal("0.000001"))


def is_priced(model: str) -> bool:
    return model in PRICING


def is_premium(model: str) -> bool:
    price = PRICING.get(model)
    return price.premium if price else False
