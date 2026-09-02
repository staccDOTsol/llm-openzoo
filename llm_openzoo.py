import json
import os
import time
from pathlib import Path

import click
import httpx
import llm
from llm.default_plugins.openai_models import AsyncChat, Chat
from llm.errors import NeedsKeyException

# The local `npx openzoo` proxy: OpenAI-compatible, pays each call over x402
# from a local burner wallet, ignores the API key. This is the key-free path.
DEFAULT_API_BASE = "http://localhost:8402/v1"
# The hosted gateway answers 402 unless the caller pays x402 or presents an
# OpenZoo subscription key (`ozk_live_...`). Only its model catalog is free;
# we use it as a fallback for listing models when the local proxy is not up.
HOSTED_API_BASE = "https://api.openzoo.fun/v1"
DEFAULT_KEY = "sk-openzoo"


def get_openzoo_api_base():
    """API base for OpenZoo.

    Defaults to the local `npx openzoo` proxy (http://localhost:8402/v1).
    Set OPENZOO_API_BASE (or the older OPENZOO_BASE_URL) to point somewhere
    else, e.g. the hosted gateway if you hold a subscription key.
    """
    base = os.environ.get("OPENZOO_API_BASE") or os.environ.get(
        "OPENZOO_BASE_URL", DEFAULT_API_BASE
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
        # The local proxy is not running (or the custom base is down): the
        # hosted catalog is free to read, so models still show up. Completions
        # will only work once the proxy is up (or the base is reachable).
        data = fetch_cached_json(
            url=HOSTED_API_BASE + "/models", path=path, cache_timeout=cache_timeout
        )
    return data["data"]


def get_model_ids(skip_cache=False):
    return [model["id"] for model in get_openzoo_models(skip_cache=skip_cache)]


class _OpenZooKeyMixin:
    """The local `npx openzoo` proxy needs no account and ignores the key.

    We still participate in llm's key machinery (llm keys set openzoo /
    OPENZOO_API_KEY are honored - that is how you pass an OpenZoo subscription
    key `ozk_live_...` when pointing OPENZOO_API_BASE at the hosted gateway),
    but when no key is configured we fall back to the placeholder 'sk-openzoo'
    instead of raising NeedsKeyException, because the proxy does not need one.
    """

    needs_key = "openzoo"
    key_env_var = "OPENZOO_API_KEY"

    def get_key(self, explicit_key=None):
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
    # No key gate: the local proxy needs no account and the model catalog is
    # free to read (from the proxy, or from the hosted gateway as a fallback).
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

    # Create directories if not exist
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.is_file():
        # Get the file's modification time
        mod_time = path.stat().st_mtime
        # Check if it's more than the cache_timeout old
        if time.time() - mod_time < cache_timeout:
            # If not, load the file
            with open(path, "r") as file:
                return json.load(file)

    # Try to download the data
    try:
        response = httpx.get(url, follow_redirects=True)
        response.raise_for_status()

        # If successful, write to the file
        with open(path, "w") as file:
            json.dump(response.json(), file)

        return response.json()
    except httpx.HTTPError:
        # If there's an existing file, load it
        if path.is_file():
            with open(path, "r") as file:
                return json.load(file)
        else:
            # If not, raise an error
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
        "Commands relating to the llm-openzoo plugin"

    @openzoo.command()
    @click.option("--free", is_flag=True, help="List free models")
    @click.option("json_", "--json", is_flag=True, help="Output as JSON")
    def models(free, json_):
        "List of OpenZoo models"
        all_models = get_openzoo_models()
        if free:
            all_models = [model for model in all_models if is_free(model)]
        if json_:
            click.echo(json.dumps(all_models, indent=2))
        else:
            for model in all_models:
                bits = []
                bits.append(f"- id: {model['id']}")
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
        "Refresh the list of available OpenZoo models"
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
