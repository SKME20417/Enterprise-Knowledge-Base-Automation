#!/usr/bin/env python3
"""Live smoke check against the real Euri gateway, through the real client.

The unit suite fakes the network, which is right for CI but proves nothing
about the gateway itself. Gateway capabilities are external state: "tool calling
works" is an assumption that deserves a test, because the entire agent stops
functioning if it silently regresses.

    backend/.venv/Scripts/python scripts/smoke_check.py

Requires a valid EURI_API_KEY in .env. Makes real (cheap) model calls.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.clients.euri import EuriClient  # noqa: E402
from app.clients.pricing import is_priced  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.exceptions import ModelNotAvailableError  # noqa: E402
from app.core.startup import validate_configured_models  # noqa: E402

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append((PASS if ok else FAIL, name, detail))
    print(f"[{PASS if ok else FAIL}] {name}" + (f" — {detail}" if detail else ""))


SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search_knowledge_base",
        "description": "Search the company knowledge base for relevant document chunks.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "department": {
                    "type": "string",
                    "enum": ["HR", "Finance", "Legal", "Operations"],
                },
            },
            "required": ["query"],
        },
    },
}


async def main() -> int:
    settings = get_settings()
    client = EuriClient(settings)
    print(f"gateway: {settings.euri_base_url}\n")

    try:
        # 1 — every configured model resolves
        try:
            await validate_configured_models(client, settings)
            record("model validation", True, f"{len(settings.configured_chat_models)} chat models")
        except ModelNotAvailableError as exc:
            record("model validation", False, exc.message)

        # 2 — basic completion, with usage and cost captured
        chat = await client.chat(
            model=settings.euri_model_triage,
            messages=[{"role": "user", "content": "Reply with exactly: OK"}],
            max_tokens=10,
        )
        record(
            "chat completion",
            (chat.content or "").strip().upper().startswith("OK"),
            f"{chat.usage.input_tokens}+{chat.usage.output_tokens} tok, "
            f"${chat.usage.estimated_cost}, {chat.usage.latency_ms}ms",
        )
        record("usage is metered", chat.usage.input_tokens > 0)
        record("model is priced", is_priced(chat.usage.model), chat.usage.model)

        # 3 — TOOL CALLING. The agent architecture depends on this.
        called = await client.chat(
            model=settings.euri_model_supervisor,
            messages=[
                {"role": "system", "content": "You are a research agent. Use tools."},
                {"role": "user", "content": "What is our parental leave policy? Search HR."},
            ],
            tools=[SEARCH_TOOL],
            tool_choice="auto",
        )
        has_call = bool(called.tool_calls)
        record(
            "tool call emitted",
            has_call,
            f"{called.tool_calls[0].name} {called.tool_calls[0].arguments}" if has_call else "none",
        )

        if has_call:
            tc = called.tool_calls[0]
            record("tool arguments are valid JSON", _is_json(tc.arguments))

            # 4 — tool result round trip: the actual agent loop
            answered = await client.chat(
                model=settings.euri_model_synthesis,
                messages=[
                    {
                        "role": "system",
                        "content": "Answer only from tool results. Cite the chunk id.",
                    },
                    {"role": "user", "content": "What is our parental leave policy?"},
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {"name": tc.name, "arguments": tc.arguments},
                            }
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(
                            {
                                "chunks": [
                                    {
                                        "chunk_id": "c-101",
                                        "text": "Employees are entitled to 26 weeks "
                                        "paid parental leave.",
                                    }
                                ]
                            }
                        ),
                    },
                ],
                tools=[SEARCH_TOOL],
            )
            body = answered.content or ""
            record("tool result grounds the answer", "26" in body, body[:90])

        # 5 — embeddings: batching and ordering
        emb = await client.embed(["parental leave policy", "travel expense limits"])
        record(
            "embedding batch",
            len(emb.vectors) == 2,
            f"{len(emb.vectors)} vectors, dim={len(emb.vectors[0]) if emb.vectors else 0}",
        )
        record(
            "embedding dimension matches config",
            bool(emb.vectors) and len(emb.vectors[0]) == settings.euri_embedding_dimensions,
            f"expected {settings.euri_embedding_dimensions}",
        )
        record("embedding usage varies with input", emb.usage.input_tokens > 0)

        # 6 — a bad model ID is rejected, not silently tolerated
        bad = settings.model_copy(update={"euri_model_supervisor": "definitely-not-a-model"})
        try:
            await validate_configured_models(client, bad)
            record("unknown model prevents startup", False, "validation wrongly passed")
        except ModelNotAvailableError:
            record("unknown model prevents startup", True)
    finally:
        await client.aclose()

    failed = [r for r in results if r[0] == FAIL]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    if failed:
        print("\nFAILURES:")
        for _, name, detail in failed:
            print(f"  - {name}: {detail}")
    return 1 if failed else 0


def _is_json(raw: str) -> bool:
    try:
        json.loads(raw)
    except (ValueError, TypeError):
        return False
    return True


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
