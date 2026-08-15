"""Redaction is a security control, not a nicety.

A leaked key in CloudWatch is a leaked key. These tests are permanent.
"""

from __future__ import annotations

import pytest

from app.core.logging import REDACTED, redact_processor

REAL_LOOKING_KEY = "euri-" + "c" * 64
REAL_LOOKING_JWT = (
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1g"
)


@pytest.mark.parametrize(
    "field",
    [
        "password",
        "euri_api_key",
        "api_key",
        "authorization",
        "access_token",
        "jwt",
        "session_id",
        "aws_secret",
        "user_credential",
        "presigned_url",
        "private_key",
    ],
)
def test_sensitive_field_names_are_redacted(field: str) -> None:
    out = redact_processor(None, "info", {"event": "x", field: "super-secret-value"})
    assert out[field] == REDACTED
    assert "super-secret-value" not in str(out)


@pytest.mark.parametrize(
    "value",
    [
        REAL_LOOKING_KEY,
        "lsv2_pt_" + "a" * 32,
        "AKIAIOSFODNN7EXAMPLE",  # secret-scan: allow — AWS's published example key
        "ghp_" + "b" * 36,
        "Bearer abcdefghijklmnopqrstuvwxyz123456",
        REAL_LOOKING_JWT,
    ],
)
def test_credential_shaped_values_are_redacted_in_any_field(value: str) -> None:
    """A key pasted into an innocuous field must still be caught.

    This is the case field-name matching alone would miss — e.g. an exception
    message that happens to contain the Authorization header.
    """
    out = redact_processor(None, "info", {"event": "x", "detail": f"failed with {value}"})
    assert value not in str(out)
    assert REDACTED in out["detail"]


def test_redaction_recurses_into_nested_structures() -> None:
    event = {
        "event": "call",
        "payload": {
            "headers": {"authorization": "Bearer xyz"},
            "items": [{"api_key": "k1"}, {"safe": "keep-me"}],
        },
    }
    out = redact_processor(None, "info", event)
    assert out["payload"]["headers"]["authorization"] == REDACTED
    assert out["payload"]["items"][0]["api_key"] == REDACTED
    assert out["payload"]["items"][1]["safe"] == "keep-me"


def test_ordinary_values_survive() -> None:
    out = redact_processor(
        None, "info", {"event": "http_request", "path": "/chat", "status_code": 200}
    )
    assert out["path"] == "/chat"
    assert out["status_code"] == 200
