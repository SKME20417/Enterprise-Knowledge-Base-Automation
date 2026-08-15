"""Qdrant client and collection bootstrap.

Retrieval itself lands in Phase 6. What matters here is the collection schema:
`tenant_id` and `department_id` get **payload indexes**, because filtered search
without them degrades badly at scale — and a filter that is slow is a filter
someone eventually proposes removing.
"""

from __future__ import annotations

from qdrant_client import AsyncQdrantClient, models

from app.core.config import Settings
from app.core.exceptions import ExternalServiceError
from app.core.logging import get_logger

logger = get_logger(__name__)

#: Payload fields that must be indexed for filtered search to stay fast.
#: The first two are the isolation boundary — see SECURITY.md T-AI5.
KEYWORD_INDEXED_FIELDS = (
    "tenant_id",
    "department_id",
    "document_id",
    "modality",
    "language",
)
INTEGER_INDEXED_FIELDS = ("created_at", "document_version")


def create_qdrant_client(settings: Settings) -> AsyncQdrantClient:
    api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    return AsyncQdrantClient(url=settings.qdrant_url, api_key=api_key, timeout=30)


async def ensure_collection(client: AsyncQdrantClient, settings: Settings) -> bool:
    """Create the collection and payload indexes if absent.

    Idempotent: safe to call on every boot. Returns True if it created
    something, False if everything already existed.
    """
    name = settings.qdrant_collection
    existing = await client.collection_exists(name)

    if not existing:
        await client.create_collection(
            collection_name=name,
            vectors_config=models.VectorParams(
                size=settings.euri_embedding_dimensions,
                distance=models.Distance.COSINE,
            ),
            hnsw_config=models.HnswConfigDiff(m=16, ef_construct=128),
        )
        logger.info(
            "qdrant_collection_created",
            collection=name,
            dimensions=settings.euri_embedding_dimensions,
        )

    for field in KEYWORD_INDEXED_FIELDS:
        await _ensure_index(client, name, field, models.PayloadSchemaType.KEYWORD)
    for field in INTEGER_INDEXED_FIELDS:
        await _ensure_index(client, name, field, models.PayloadSchemaType.INTEGER)

    return not existing


async def _ensure_index(
    client: AsyncQdrantClient,
    collection: str,
    field: str,
    schema: models.PayloadSchemaType,
) -> None:
    try:
        await client.create_payload_index(
            collection_name=collection, field_name=field, field_schema=schema, wait=True
        )
    except Exception as exc:
        # Creating an index that already exists is a no-op we want to tolerate,
        # but any other failure must surface.
        message = str(exc).lower()
        if "already exists" in message or "already indexed" in message:
            return
        raise ExternalServiceError(f"failed to create payload index on {field}: {exc}") from exc


async def verify_collection(client: AsyncQdrantClient, settings: Settings) -> None:
    """Confirm the live collection matches configuration.

    A dimension mismatch means the embedding model changed without a re-index.
    Every subsequent upsert would fail, and any surviving vectors would be
    incomparable — better to refuse at boot than to corrupt the index.
    """
    info = await client.get_collection(settings.qdrant_collection)
    params = info.config.params.vectors
    size = params.size if isinstance(params, models.VectorParams) else None
    if size is not None and size != settings.euri_embedding_dimensions:
        raise ExternalServiceError(
            f"Qdrant collection '{settings.qdrant_collection}' has {size} dimensions, "
            f"but the configured embedding model produces "
            f"{settings.euri_embedding_dimensions}. A re-index is required."
        )
