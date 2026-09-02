import json
import os

import pytest

import llm_openzoo

MOCK_MODELS = {
    "object": "list",
    "data": [
        {
            "id": "z-ai/glm-5.3-flash",
            "object": "model",
            "owned_by": "openrouter",
            "pricing": {"prompt": 7.5e-8, "completion": 2.5e-7, "unit": "USD"},
            "prompt_price_per_1m": 0.075,
            "completion_price_per_1m": 0.25,
            "context_length": 128000000,
            "max_output_tokens": 131072,
        },
        {
            "id": "inclusionai/ling-3.0-flash-fin:free",
            "object": "model",
            "owned_by": "openrouter",
            "pricing": {"prompt": 0, "completion": 0, "unit": "USD"},
            "prompt_price_per_1m": 0,
            "completion_price_per_1m": 0,
            "context_length": 128000000,
        },
    ],
}


@pytest.fixture(autouse=True)
def isolated_llm_user_dir(tmp_path, monkeypatch):
    """Point llm.user_dir() at a temp dir so tests never touch the real cache/keys."""
    monkeypatch.setenv("LLM_USER_PATH", str(tmp_path / "llm-user-dir"))
    monkeypatch.delenv("OPENZOO_API_KEY", raising=False)
    monkeypatch.delenv("OPENZOO_BASE_URL", raising=False)
    monkeypatch.delenv("OPENZOO_API_BASE", raising=False)
    yield tmp_path


def test_defaults_to_local_proxy():
    assert llm_openzoo.DEFAULT_API_BASE == "http://localhost:8402/v1"
    assert llm_openzoo.get_openzoo_api_base() == "http://localhost:8402/v1"


def test_get_models_fetches_and_caches(httpx_mock, isolated_llm_user_dir):
    httpx_mock.add_response(
        url="http://localhost:8402/v1/models", json=MOCK_MODELS
    )
    models = llm_openzoo.get_openzoo_models()
    assert [m["id"] for m in models] == [
        "z-ai/glm-5.3-flash",
        "inclusionai/ling-3.0-flash-fin:free",
    ]
    # Second call must be served from the cache (httpx_mock would raise on
    # an unexpected second request since we only registered one response)
    models_again = llm_openzoo.get_openzoo_models()
    assert models_again == models
    cache_path = (
        isolated_llm_user_dir / "llm-user-dir" / "openzoo_models.json"
    )
    assert cache_path.is_file()
    assert json.loads(cache_path.read_text())["data"][0]["id"] == "z-ai/glm-5.3-flash"


def test_get_models_falls_back_to_hosted_catalog(httpx_mock):
    import httpx

    # Local proxy not running: the free hosted catalog is used instead
    httpx_mock.add_exception(
        httpx.ConnectError("refused"), url="http://localhost:8402/v1/models"
    )
    httpx_mock.add_response(
        url="https://api.openzoo.fun/v1/models", json=MOCK_MODELS
    )
    models = llm_openzoo.get_openzoo_models()
    assert [m["id"] for m in models] == [
        "z-ai/glm-5.3-flash",
        "inclusionai/ling-3.0-flash-fin:free",
    ]


def test_register_models(httpx_mock):
    httpx_mock.add_response(
        url="http://localhost:8402/v1/models", json=MOCK_MODELS
    )
    registered = []
    llm_openzoo.register_models(
        lambda model, async_model=None: registered.append((model, async_model))
    )
    assert len(registered) == 2
    model, async_model = registered[0]
    assert model.model_id == "openzoo/z-ai/glm-5.3-flash"
    assert model.model_name == "z-ai/glm-5.3-flash"
    assert model.api_base == "http://localhost:8402/v1"
    assert isinstance(model, llm_openzoo.OpenZooChat)
    assert isinstance(async_model, llm_openzoo.OpenZooAsyncChat)


def test_register_models_survives_network_failure(httpx_mock):
    import httpx

    # Neither the local proxy nor the hosted catalog is reachable
    httpx_mock.add_exception(httpx.ConnectError("offline"))
    httpx_mock.add_exception(httpx.ConnectError("offline"))
    registered = []
    # No cache + no network: should register nothing, not raise
    llm_openzoo.register_models(lambda *args: registered.append(args))
    assert registered == []


def test_key_defaults_to_sk_openzoo():
    model = llm_openzoo.OpenZooChat(
        model_id="openzoo/z-ai/glm-5.3-flash",
        model_name="z-ai/glm-5.3-flash",
        api_base="http://localhost:8402/v1",
    )
    assert model.needs_key == "openzoo"
    assert model.key_env_var == "OPENZOO_API_KEY"
    assert model.get_key() == "sk-openzoo"


def test_key_env_var_wins(monkeypatch):
    monkeypatch.setenv("OPENZOO_API_KEY", "ozk_live_example")
    model = llm_openzoo.OpenZooChat(
        model_id="openzoo/z-ai/glm-5.3-flash",
        model_name="z-ai/glm-5.3-flash",
        api_base="https://api.openzoo.fun/v1",
    )
    assert model.get_key() == "ozk_live_example"


def test_api_base_env_override(monkeypatch, httpx_mock):
    monkeypatch.setenv("OPENZOO_API_BASE", "https://api.openzoo.fun/v1/")
    httpx_mock.add_response(
        url="https://api.openzoo.fun/v1/models", json=MOCK_MODELS
    )
    registered = []
    llm_openzoo.register_models(
        lambda model, async_model=None: registered.append(model)
    )
    assert registered[0].api_base == "https://api.openzoo.fun/v1"


def test_legacy_base_url_env_still_honored(monkeypatch, httpx_mock):
    monkeypatch.setenv("OPENZOO_BASE_URL", "http://localhost:8412/v1")
    httpx_mock.add_response(
        url="http://localhost:8412/v1/models", json=MOCK_MODELS
    )
    registered = []
    llm_openzoo.register_models(
        lambda model, async_model=None: registered.append(model)
    )
    assert registered[0].api_base == "http://localhost:8412/v1"


def test_is_free_and_pricing_format():
    paid, free = MOCK_MODELS["data"]
    assert not llm_openzoo.is_free(paid)
    assert llm_openzoo.is_free(free)
    assert llm_openzoo.format_pricing(paid) == "input $0.075/M, output $0.25/M"


@pytest.mark.skipif(
    not os.environ.get("OPENZOO_LIVE_TESTS"),
    reason="Set OPENZOO_LIVE_TESTS=1 to hit the real OpenZoo API (free catalog call)",
)
def test_live_models_endpoint():
    import httpx

    response = httpx.get(
        "https://api.openzoo.fun/v1/models", follow_redirects=True
    )
    response.raise_for_status()
    data = response.json()["data"]
    assert isinstance(data, list) and len(data) > 0
    assert all("id" in model for model in data)
