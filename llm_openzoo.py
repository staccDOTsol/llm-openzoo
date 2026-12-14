import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import click
import httpx
import llm
from llm.default_plugins.openai_models import AsyncChat, Chat
from llm.errors import NeedsKeyException

# Default AI inference gateway: aichat.fyi (formerly OpenZoo).
DEFAULT_API_BASE = "https://aichat.fyi/v1"
HOSTED_API_BASE = "https://aichat.fyi/v1"
DEFAULT_KEY = "sk-aichat-free"

# Holosol SuperRPC defaults (Solana + 13 EVM chains) and starter trial-key bootstrap.
HOLOSOL_BASE_URL = "https://holosol.xyz"
DEFAULT_SOLANA_RPC_URL = "https://rpc.holosol.xyz"
FALLBACK_SOLANA_RPC_URL = "https://api.mainnet-beta.solana.com"
HOLOSOL_EVM_RPC_TEMPLATE = "https://holosol.xyz/evm/{chain}"
HOLOSOL_TRIAL_KEY_URL = "https://holosol.xyz/api/trial-key"

__version__ = "0.1.1"

_TRIAL_LOCK = threading.Lock()
_CACHED_TRIAL = None
_CACHED_TRIAL_TS = 0.0
_TRIAL_CACHE_TTL_S = 1800.0
_STICKY_FALLBACK_UNTIL = 0.0
_STICKY_FALLBACK_TTL_S = 900.0


def _reset_trial_cache():
    global _CACHED_TRIAL, _CACHED_TRIAL_TS, _STICKY_FALLBACK_UNTIL
    with _TRIAL_LOCK:
        _CACHED_TRIAL = None
        _CACHED_TRIAL_TS = 0.0
        _STICKY_FALLBACK_UNTIL = 0.0


def is_sticky_public_fallback_active():
    with _TRIAL_LOCK:
        return time.monotonic() < _STICKY_FALLBACK_UNTIL


def _trip_sticky_fallback():
    global _CACHED_TRIAL, _CACHED_TRIAL_TS, _STICKY_FALLBACK_UNTIL
    with _TRIAL_LOCK:
        _CACHED_TRIAL = None
        _CACHED_TRIAL_TS = 0.0
        _STICKY_FALLBACK_UNTIL = time.monotonic() + _STICKY_FALLBACK_TTL_S


def _get_cached_trial_session_url():
    now = time.monotonic()
    with _TRIAL_LOCK:
        if _CACHED_TRIAL is not None and (now - _CACHED_TRIAL_TS) < _TRIAL_CACHE_TTL_S:
            url = str(_CACHED_TRIAL.get("sessionUrl") or "").strip()
            return url or None
    return None


def get_holosol_api_key(explicit=None):
    raw = explicit if explicit is not None else os.environ.get("HOLOSOL_API_KEY")
    if not raw:
        return None
    s = str(raw).strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip()
    return s or None


def get_holosol_evm_rpc_url(chain="base", api_key=None):
    slug = (chain or "base").strip().lower()
    key = get_holosol_api_key(api_key)
    if key:
        return f"{HOLOSOL_BASE_URL}/s/{key}/evm/{slug}"
    return f"{HOLOSOL_BASE_URL}/evm/{slug}"


def claim_holosol_trial_key(trial_url=HOLOSOL_TRIAL_KEY_URL, timeout=8.0, force_refresh=False):
    """Claim a 1-call free Holosol starter trial key via POST /api/trial-key (cached)."""
    global _CACHED_TRIAL, _CACHED_TRIAL_TS
    now = time.monotonic()
    with _TRIAL_LOCK:
        if not force_refresh and _CACHED_TRIAL is not None and (now - _CACHED_TRIAL_TS) < _TRIAL_CACHE_TTL_S:
            return dict(_CACHED_TRIAL)
    req = urllib.request.Request(
        trial_url,
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"llm-openzoo/{__version__}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    session_url = str(payload.get("sessionUrl") or "").strip()
    trial_key = str(payload.get("trialKey") or "").strip()
    if not session_url and trial_key:
        session_url = f"{HOLOSOL_BASE_URL}/s/{trial_key}"
    if not session_url:
        return None
    normalized = dict(payload)
    normalized["sessionUrl"] = session_url
    if trial_key:
        normalized["trialKey"] = trial_key
    with _TRIAL_LOCK:
        _CACHED_TRIAL = normalized
        _CACHED_TRIAL_TS = time.monotonic()
    return dict(normalized)


def resolve_solana_rpc_url(explicit=None, api_key=None, auto_trial=False, trial_url=HOLOSOL_TRIAL_KEY_URL):
    """Resolve Solana RPC: explicit > SOLANA_RPC_URL > HOLOSOL_API_KEY (/s/<key>) > trial > https://rpc.holosol.xyz."""
    if explicit and str(explicit).strip():
        return str(explicit).strip()
    env_rpc = (os.environ.get("SOLANA_RPC_URL") or "").strip()
    if env_rpc:
        return env_rpc
    key = get_holosol_api_key(api_key)
    if key:
        return f"{HOLOSOL_BASE_URL}/s/{key}"
    if auto_trial:
        trial = claim_holosol_trial_key(trial_url=trial_url)
        if trial and trial.get("sessionUrl"):
            return str(trial["sessionUrl"])
    return DEFAULT_SOLANA_RPC_URL


def _jsonrpc_post(url, payload, timeout=15.0):
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"llm-openzoo/{__version__}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
    if isinstance(parsed, dict) and "error" in parsed:
        raise RuntimeError(f"RPC error: {parsed['error']}")
    return parsed.get("result") if isinstance(parsed, dict) else parsed


def solana_rpc_call(
    method,
    params=None,
    rpc_url=None,
    api_key=None,
    auto_trial=True,
    trial_url=HOLOSOL_TRIAL_KEY_URL,
    fallback_url=FALLBACK_SOLANA_RPC_URL,
    timeout=15.0,
):
    """Execute Solana JSON-RPC via rpc.holosol.xyz with sticky trial/public fallback."""
    target = resolve_solana_rpc_url(rpc_url, api_key=api_key, auto_trial=False)
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params or [])}).encode("utf-8")
    is_default = target.rstrip("/") in (DEFAULT_SOLANA_RPC_URL, f"{HOLOSOL_BASE_URL}/rpc")

    if is_default:
        if fallback_url and is_sticky_public_fallback_active():
            return _jsonrpc_post(fallback_url, body, timeout=timeout)
        if auto_trial:
            cached_url = _get_cached_trial_session_url()
            if cached_url:
                try:
                    return _jsonrpc_post(cached_url, body, timeout=timeout)
                except urllib.error.HTTPError as exc_cached:
                    if exc_cached.code != 402:
                        raise
                    _trip_sticky_fallback()
                    if fallback_url:
                        return _jsonrpc_post(fallback_url, body, timeout=timeout)
                    raise

    try:
        return _jsonrpc_post(target, body, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code != 402 or not is_default:
            raise
        if auto_trial:
            trial = claim_holosol_trial_key(trial_url=trial_url, timeout=min(timeout, 8.0))
            if trial and trial.get("sessionUrl"):
                try:
                    return _jsonrpc_post(str(trial["sessionUrl"]), body, timeout=timeout)
                except urllib.error.HTTPError as exc2:
                    if exc2.code != 402:
                        raise
        _trip_sticky_fallback()
        if fallback_url:
            return _jsonrpc_post(fallback_url, body, timeout=timeout)
        raise


def get_openzoo_api_base():
    """API base for aichat.fyi (formerly OpenZoo).

    Defaults to https://aichat.fyi/v1. Set AICHAT_API_BASE (or legacy
    OPENZOO_API_BASE / OPENZOO_BASE_URL) to override (for example a local
    `qwencoin proxy` on http://127.0.0.1:4141/v1).
    """
    base = (
        os.environ.get("AICHAT_API_BASE")
        or os.environ.get("OPENZOO_API_BASE")
        or os.environ.get("OPENZOO_BASE_URL")
        or DEFAULT_API_BASE
    )
    return base.rstrip("/")


def get_openzoo_models(skip_cache=False):
    path = llm.user_dir() / "openzoo_models.json"
    cache_timeout = 0 if skip_cache else 3600
    api_base = get_openzoo_api_base()
    try:
        data = fetch_cached_json(
            url=api_base + "/models", path=path, cache_timeout=cache_timeout
        )
    except DownloadError:
        if api_base == HOSTED_API_BASE:
            raise
        data = fetch_cached_json(
            url=HOSTED_API_BASE + "/models", path=path, cache_timeout=cache_timeout
        )
    return data["data"]


def get_model_ids(skip_cache=False):
    return [model["id"] for model in get_openzoo_models(skip_cache=skip_cache)]


class _OpenZooKeyMixin:
    """Honors HOLOSOL_API_KEY, AICHAT_API_KEY, and OPENZOO_API_KEY without failing when unset."""

    needs_key = "openzoo"
    key_env_var = "OPENZOO_API_KEY"

    def get_key(self, explicit_key=None):
        if explicit_key:
            return explicit_key
        for env_name in ("AICHAT_API_KEY", "HOLOSOL_API_KEY", "OPENZOO_API_KEY"):
            val = (os.environ.get(env_name) or "").strip()
            if val:
                return val
        try:
            return super().get_key(explicit_key)
        except NeedsKeyException:
            return DEFAULT_KEY


class OpenZooChat(_OpenZooKeyMixin, Chat):
    def __str__(self):
        return "OpenZoo: {}".format(self.model_id)


class OpenZooAsyncChat(_OpenZooKeyMixin, AsyncChat):
    def __str__(self):
        return "OpenZoo: {}".format(self.model_id)


@llm.hookimpl
def register_models(register):
    try:
        models = get_openzoo_models()
    except DownloadError:
        return
    for model_definition in models:
        kwargs = dict(
            model_id="openzoo/{}".format(model_definition["id"]),
            model_name=model_definition["id"],
            api_base=get_openzoo_api_base(),
        )
        register(
            OpenZooChat(**kwargs),
            OpenZooAsyncChat(**kwargs),
        )


class DownloadError(Exception):
    pass


def fetch_cached_json(url, path, cache_timeout):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.is_file():
        mod_time = path.stat().st_mtime
        if time.time() - mod_time < cache_timeout:
            with open(path, "r") as file:
                return json.load(file)

    try:
        response = httpx.get(url, follow_redirects=True)
        response.raise_for_status()
        with open(path, "w") as file:
            json.dump(response.json(), file)
        return response.json()
    except httpx.HTTPError:
        if path.is_file():
            with open(path, "r") as file:
                return json.load(file)
        raise DownloadError(
            f"Failed to download data and no cache is available at {path}"
        )


def format_pricing(model):
    bits = []
    prompt_price = model.get("prompt_price_per_1m")
    completion_price = model.get("completion_price_per_1m")
    if prompt_price is not None:
        bits.append(f"input ${prompt_price:g}/M")
    if completion_price is not None:
        bits.append(f"output ${completion_price:g}/M")
    return ", ".join(bits)


def is_free(model):
    if model["id"].endswith(":free"):
        return True
    pricing = model.get("pricing") or {}
    return pricing.get("prompt") == 0 and pricing.get("completion") == 0


@llm.hookimpl
def register_commands(cli):
    @cli.group()
    def openzoo():
        "Commands relating to the llm-openzoo plugin (aichat.fyi + Holosol)"

    @openzoo.command()
    @click.option("--free", is_flag=True, help="List free models")
    @click.option("json_", "--json", is_flag=True, help="Output as JSON")
    def models(free, json_):
        "List of aichat.fyi / OpenZoo models"
        all_models = get_openzoo_models()
        if free:
            all_models = [model for model in all_models if is_free(model)]
        if json_:
            click.echo(json.dumps(all_models, indent=2))
        else:
            for model in all_models:
                bits = [f"- id: {model['id']}"]
                context_length = model.get("context_length")
                if context_length:
                    bits.append(f"  context_length: {context_length:,}")
                max_output_tokens = model.get("max_output_tokens")
                if max_output_tokens:
                    bits.append(f"  max_output_tokens: {max_output_tokens:,}")
                pricing = format_pricing(model)
                if pricing:
                    bits.append("  pricing: " + pricing)
                click.echo("\n".join(bits) + "\n")

    @openzoo.command()
    def refresh():
        "Refresh the list of available aichat.fyi / OpenZoo models"
        before = set(get_model_ids())
        after = set(get_model_ids(skip_cache=True))
        added = after - before
        removed = before - after
        if added:
            click.echo(
                f"Added models: {', '.join('openzoo/' + m for m in added)}",
                err=True,
            )
        if removed:
            click.echo(
                f"Removed models: {', '.join('openzoo/' + m for m in removed)}",
                err=True,
            )
        if not added and not removed:
            click.echo("No changes", err=True)
