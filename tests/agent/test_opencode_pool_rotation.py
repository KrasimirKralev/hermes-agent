"""A spare OpenCode key takes over mid-turn on either wire, but only at the session's relay (#177271)."""

import hermes_yaml as yaml
import pytest

from agent.agent_runtime_helpers import recover_with_credential_pool
from hermes_constants import get_hermes_home


class _Session:
    """The runtime Hermes resolved, with the real pool and the real recovery helper."""

    _fallback_activated = False

    def __init__(self, model, runtime):
        self.model, self.provider, self.base_url = model, runtime["provider"], runtime["base_url"]
        self.api_key, self._credential_pool = runtime["api_key"], runtime["credential_pool"]
        self._credential_pool_entry_id = next(
            e.id for e in self._credential_pool.entries() if e.runtime_api_key == self.api_key)

    def _swap_credential(self, entry):
        self.api_key, self._credential_pool_entry_id = entry.runtime_api_key, entry.id
        return True

    def _is_entitlement_failure(self, error_context, status_code):
        return False


@pytest.fixture
def session(monkeypatch):
    def build(model):
        from hermes_cli.runtime_provider import resolve_runtime_provider

        for name, value in {"OPENCODE_GO_API_KEY": "key-one", "OPENCODE_GO_API_KEY_2": "key-two",
                            "OPENCODE_GO_BASE_URL": "http://127.0.0.1:9/v1"}.items():
            monkeypatch.setenv(name, value)
        (get_hermes_home() / "config.yaml").write_text(
            yaml.safe_dump({"model": {"provider": "opencode-go", "default": model}}), encoding="utf-8")
        return _Session(model, resolve_runtime_provider(requested="opencode-go"))
    return build


def _hit_quota(agent):
    return recover_with_credential_pool(
        agent, status_code=429, has_retried_429=True, error_context={"message": "quota exceeded"})[0]


@pytest.mark.parametrize("model", ["claude-haiku-5-5", "glm-5.2"])
def test_quota_on_the_first_key_moves_the_turn_to_the_second(session, model):
    agent = session(model)
    assert agent.api_key == "key-one"

    assert _hit_quota(agent) is True
    assert agent.api_key == "key-two"


def test_a_session_at_another_relay_keeps_its_key(session):
    agent = session("claude-haiku-5-5")
    agent.base_url = "https://proxy.example/zen/go"

    assert _hit_quota(agent) is False
    assert agent.api_key == "key-one"
