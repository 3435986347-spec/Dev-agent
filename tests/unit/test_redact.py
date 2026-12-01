from __future__ import annotations

import pytest

from devagent.core.redact import redact, redact_obj


@pytest.mark.parametrize(
    ("raw", "must_not_contain"),
    [
        ("api_key=sk-abcdef1234567890abcdef", "abcdef1234567890"),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig", "eyJhbGciOiJIUzI1NiJ9"),
        ("AWS AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
        ("token: 'supersecretvalue'", "supersecretvalue"),
        ("password=hunter2hunter2", "hunter2hunter2"),
    ],
)
def test_secrets_are_masked(raw: str, must_not_contain: str) -> None:
    cleaned = redact(raw)
    assert must_not_contain not in cleaned
    assert "***" in cleaned


def test_redact_is_idempotent() -> None:
    once = redact("api_key=sk-abcdef1234567890abcdef")
    assert redact(once) == once


def test_pem_block_is_masked() -> None:
    pem = (
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----"
    )
    assert "MIIEowIBAAKCAQEA" not in redact(pem)


def test_plain_text_untouched() -> None:
    text = "assert 3 == 4 失败在 app/store.py"
    assert redact(text) == text


def test_redact_obj_walks_containers() -> None:
    payload = {"a": ["sk-abcdef1234567890abcdef"], "b": {"token": "x" * 20}}
    cleaned = redact_obj(payload)
    assert "sk-abcdef1234567890abcdef" not in str(cleaned)
    assert cleaned["b"]["token"] == "***"
