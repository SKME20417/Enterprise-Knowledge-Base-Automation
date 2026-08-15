"""Startup validation.

Configuration errors should stop the process, not wait to surface on a user's
first request. A container that fails its health check is visible immediately
and never receives traffic; a container that boots happily and then 500s on the
first question looks like an application bug and costs an afternoon to find.
"""

from __future__ import annotations

from app.clients.euri import EuriClient
from app.clients.pricing import UNUSABLE_MODELS, is_priced
from app.core.config import Settings
from app.core.exceptions import GatewayError, ModelNotAvailableError
from app.core.logging import get_logger

logger = get_logger(__name__)


async def validate_configured_models(client: EuriClient, settings: Settings) -> None:
    """Verify every configured model resolves at the gateway.

    Raises `ModelNotAvailableError` if a model ID is unknown or is on the
    known-unusable list.
    """
    configured = [*settings.configured_chat_models, settings.euri_embedding_model]

    # Blocked models are checked before any network call: this catches a bad
    # config even when the gateway is unreachable.
    blocked = {m: UNUSABLE_MODELS[m] for m in configured if m in UNUSABLE_MODELS}
    if blocked:
        details = "; ".join(f"{m}: {reason}" for m, reason in blocked.items())
        raise ModelNotAvailableError(f"configured model is known-unusable — {details}")

    try:
        available = set(await client.list_models())
    except GatewayError as exc:
        # Cannot verify. Refuse to start rather than boot into an unknown state.
        raise ModelNotAvailableError(
            f"could not fetch model catalogue for startup validation: {exc.message}"
        ) from exc

    missing = sorted({m for m in configured if m not in available})
    if missing:
        raise ModelNotAvailableError(
            f"configured model(s) not available at gateway: {', '.join(missing)}"
        )

    unpriced = sorted({m for m in configured if not is_priced(m)})
    if unpriced:
        # Not fatal — a request must never fail over a pricing gap — but it
        # means those calls will record zero cost, so it needs to be loud.
        logger.warning(
            "models_missing_from_pricing_table",
            models=unpriced,
            impact="calls to these models will record an estimated cost of 0",
        )

    logger.info(
        "model_validation_passed",
        validated=len(configured),
        embedding_model=settings.euri_embedding_model,
        embedding_dimensions=settings.euri_embedding_dimensions,
    )
