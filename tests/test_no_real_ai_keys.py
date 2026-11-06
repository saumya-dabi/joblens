"""No test may reach a real AI key (PLAN global constraint), whatever the shell exports.

The deploy gate runs `make check` from an agent shell that exports ~/.hermes/.env (GEMINI_API_KEY, GOOGLE_API_KEY, ...).
A route that builds the real client directly (the feed's DR-026 auto-start calls profile_api.get_llm_client(request),
which a FastAPI dependency override does not reach) then spent real Gemini quota inside the suite. The autouse
isolation in conftest.py clears every provider key and points JOBLENS_SECRETS_FILE at an empty file, so the real
client has no key in any test. Only provider names are compared, never values.
"""

from __future__ import annotations

from joblens import llm


def test_a_test_sees_no_real_ai_key():
    assert sorted(llm.load_keys()) == []


def test_the_real_client_built_in_a_test_has_no_key():
    from joblens.config import Settings

    client = llm.LLMClient.from_settings(Settings())
    assert sorted(client.keys) == []
