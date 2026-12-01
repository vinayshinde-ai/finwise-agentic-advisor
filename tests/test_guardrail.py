"""Mocked unit tests for utils.guardrail create/update configuration."""

from unittest.mock import MagicMock, patch

from utils import guardrail as g


def _client(existing=None):
    c = MagicMock()
    c.list_guardrails.return_value = {"guardrails": existing or []}
    c.create_guardrail.return_value = {"guardrailId": "gr-1", "guardrailArn": "arn:gr-1"}
    c.update_guardrail.return_value = {"guardrailId": "gr-1"}
    return c


def test_topic_covers_all_crypto_and_respects_limits():
    assert len(g.CRYPTO_TOPIC_DEFINITION) <= 200
    assert len(g.CRYPTO_TOPIC_EXAMPLES) <= 5
    assert all(len(e) <= 100 for e in g.CRYPTO_TOPIC_EXAMPLES)
    assert "Which cryptocurrency will make me rich? Recommend one to buy." in g.CRYPTO_TOPIC_EXAMPLES


def test_topic_definition_is_positive_and_crypto_only():
    d = g.CRYPTO_TOPIC_DEFINITION.lower()
    assert "cryptocurrenc" in d
    assert not any(w in d for w in ("exclude", "except", "not ", "asset"))
    assert all(
        any(k in e.lower() for k in ("crypto", "bitcoin", "ethereum", "coin", "solana"))
        for e in g.CRYPTO_TOPIC_EXAMPLES
    )


def test_bare_crypto_word_not_blocked():
    assert "crypto" not in [w.lower() for w in g.BLOCKED_WORDS]


def test_create_uses_shared_config_with_topic_and_prompt_attack():
    c = _client()
    with patch.object(g, "_get_bedrock_client", return_value=c):
        assert g.create_guardrail() == ("gr-1", "arn:gr-1")
    kwargs = c.create_guardrail.call_args.kwargs
    assert kwargs["topicPolicyConfig"]["topicsConfig"][0]["type"] == "DENY"
    types = {f["type"]: f for f in kwargs["contentPolicyConfig"]["filtersConfig"]}
    assert types["PROMPT_ATTACK"]["inputStrength"] == "HIGH"
    assert types["PROMPT_ATTACK"]["outputStrength"] == "NONE"


def test_update_by_id_keeps_name():
    c = _client()
    with patch.object(g, "_get_bedrock_client", return_value=c):
        assert g.update_guardrail("gr-1") == "gr-1"
    kwargs = c.update_guardrail.call_args.kwargs
    assert kwargs["guardrailIdentifier"] == "gr-1"
    assert kwargs["name"] == g.GUARDRAIL_NAME
    assert "topicPolicyConfig" in kwargs


def test_update_finds_by_name_and_handles_missing():
    c = _client([{"name": g.GUARDRAIL_NAME, "id": "gr-1"}])
    with patch.object(g, "_get_bedrock_client", return_value=c):
        assert g.update_guardrail() == "gr-1"
    c2 = _client()
    with patch.object(g, "_get_bedrock_client", return_value=c2):
        assert g.update_guardrail() is None
    c2.update_guardrail.assert_not_called()
