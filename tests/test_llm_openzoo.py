import json
import os
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import pytest

import llm_openzoo

MOCK_MODELS = {
    "object": "list",
    "data": [
        {
            "id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
            "object": "model",
            "owned_by": "staccs",
            "pricing": {"prompt": 0, "completion": 0, "unit": "USD"},
            "prompt_price_per_1m": 0,
            "completion_price_per_1m": 0,
            "context_length": 65536,
            "max_output_tokens": 4096,
        },
        {
            "id": "z-ai/glm-5.3-flash",
            "object": "model",
            "owned_by": "openrouter",
            "pricing": {"prompt": 7.5e-8, "completion": 2.5e-7, "unit": "USD"},
            "prompt_price_per_1m": 0.075,
            "completion_price_per_1m": 0.25,
            "context_length": 128000,
        },
    ],
}


@pytest.fixture(autouse=True)
def isolated_llm_user_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_USER_PATH", str(tmp_path / "llm-user-dir"))
    for var in (
        "OPENZOO_API_KEY",
        "OPENZOO_BASE_URL",
        "OPENZOO_API_BASE",
        "AICHAT_API_KEY",
        "AICHAT_API_BASE",
        "HOLOSOL_API_KEY",
        "SOLANA_RPC_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    llm_openzoo._reset_trial_cache()
    yield tmp_path


def test_defaults_to_aichat_and_holosol_rpc():
    assert llm_openzoo.__version__ == "0.1.1"
    assert llm_openzoo.DEFAULT_API_BASE == "https://aichat.fyi/v1"
    assert llm_openzoo.get_openzoo_api_base() == "https://aichat.fyi/v1"
    assert llm_openzoo.DEFAULT_SOLANA_RPC_URL == "https://rpc.holosol.xyz"
    assert llm_openzoo.resolve_solana_rpc_url() == "https://rpc.holosol.xyz"
    assert llm_openzoo.get_holosol_evm_rpc_url("base") == "https://holosol.xyz/evm/base"


def test_get_models_fetches_and_caches(httpx_mock, isolated_llm_user_dir):
    httpx_mock.add_response(url="https://aichat.fyi/v1/models", json=MOCK_MODELS)
    models = llm_openzoo.get_openzoo_models()
    assert models[0]["id"] == "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"
    assert llm_openzoo.get_openzoo_models() == models


def test_register_models(httpx_mock):
    httpx_mock.add_response(url="https://aichat.fyi/v1/models", json=MOCK_MODELS)
    registered = []
    llm_openzoo.register_models(lambda m, am=None: registered.append((m, am)))
    assert len(registered) == 2
    assert registered[0][0].api_base == "https://aichat.fyi/v1"


def test_holosol_api_key_honored_and_trial_fallback(monkeypatch):
    monkeypatch.setenv("HOLOSOL_API_KEY", "hs_llm_test_9")
    model = llm_openzoo.OpenZooChat(
        model_id="openzoo/staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
        model_name="staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
        api_base="https://aichat.fyi/v1",
    )
    assert model.get_key() == "hs_llm_test_9"
    assert llm_openzoo.resolve_solana_rpc_url() == "https://holosol.xyz/s/hs_llm_test_9"
    assert llm_openzoo.get_holosol_evm_rpc_url("base") == "https://holosol.xyz/s/hs_llm_test_9/evm/base"

    monkeypatch.delenv("HOLOSOL_API_KEY", raising=False)

    class _TrialHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            if self.path == "/api/trial-key":
                b = json.dumps({"ok": True, "trialKey": "hs_trial_llm", "sessionUrl": f"http://127.0.0.1:{self.server.server_address[1]}/s/hs_trial_llm"}).encode()
            elif self.path == "/s/hs_trial_llm":
                b = json.dumps({"jsonrpc": "2.0", "id": 1, "result": 481270333}).encode()
            elif self.path == "/fb":
                b = json.dumps({"jsonrpc": "2.0", "id": 1, "result": 481270444}).encode()
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _TrialHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        orig = llm_openzoo._jsonrpc_post

        def fake(url, payload, timeout=15.0):
            if url == llm_openzoo.DEFAULT_SOLANA_RPC_URL:
                raise urllib.error.HTTPError(url, 402, "Payment Required", {}, None)
            return orig(url, payload, timeout=timeout)

        with mock.patch.object(llm_openzoo, "_jsonrpc_post", side_effect=fake):
            assert llm_openzoo.solana_rpc_call("getSlot", trial_url=f"http://127.0.0.1:{srv.server_address[1]}/api/trial-key", fallback_url=f"http://127.0.0.1:{srv.server_address[1]}/fb") == 481270333
            llm_openzoo._reset_trial_cache()
            assert llm_openzoo.solana_rpc_call("getSlot", trial_url=f"http://127.0.0.1:{srv.server_address[1]}/missing", fallback_url=f"http://127.0.0.1:{srv.server_address[1]}/fb") == 481270444
    finally:
        srv.shutdown()
        srv.server_close()


def test_is_free_and_pricing_format():
    free, paid = MOCK_MODELS["data"]
    assert llm_openzoo.is_free(free)
    assert not llm_openzoo.is_free(paid)
    assert llm_openzoo.format_pricing(paid) == "input $0.075/M, output $0.25/M"


def test_import_and_resolve_make_zero_network_calls():
    import importlib
    import urllib.request

    with mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("network call on import")):
        importlib.reload(llm_openzoo)
        assert llm_openzoo.resolve_solana_rpc_url() == "https://rpc.holosol.xyz"


def test_sticky_public_fallback_zero_repeat_402s():
    llm_openzoo._reset_trial_cache()
    hits = []

    def fake_post(url, payload, timeout=15.0):
        hits.append(url)
        if url == llm_openzoo.DEFAULT_SOLANA_RPC_URL:
            raise urllib.error.HTTPError(url, 402, "Payment Required", {}, None)
        return 800001

    with (
        mock.patch.object(llm_openzoo, "_jsonrpc_post", side_effect=fake_post),
        mock.patch.object(llm_openzoo, "claim_holosol_trial_key", return_value=None) as claim_mock,
    ):
        assert llm_openzoo.solana_rpc_call("getSlot", fallback_url="https://api.mainnet-beta.solana.com") == 800001
        assert llm_openzoo.is_sticky_public_fallback_active() is True
        assert claim_mock.call_count == 1

        # Call 2 and Call 3 make 0 fetches to rpc.holosol.xyz or /api/trial-key
        hits.clear()
        assert llm_openzoo.solana_rpc_call("getSlot", fallback_url="https://api.mainnet-beta.solana.com") == 800001
        assert llm_openzoo.solana_rpc_call("getSlot", fallback_url="https://api.mainnet-beta.solana.com") == 800001
        assert hits == ["https://api.mainnet-beta.solana.com", "https://api.mainnet-beta.solana.com"]
        assert claim_mock.call_count == 1
