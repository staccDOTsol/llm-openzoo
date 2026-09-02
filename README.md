# llm-openzoo

[LLM](https://llm.datasette.io/) plugin for models served by [OpenZoo](https://openzoo.fun) through its **local x402-paying proxy**: `npx openzoo` listens on `http://localhost:8402/v1`, speaks the OpenAI API, and pays for each call on chain from a local burner wallet. No account, no API key.

## Installation

Install this plugin in the same environment as [LLM](https://llm.datasette.io/):

```bash
llm install llm-openzoo
```

Then start the proxy (npm package [`openzoo`](https://github.com/staccDOTsol/openzoo)) and fund its wallet with USDC on Solana or Base:

```bash
npx openzoo            # OpenAI-compatible endpoint on http://localhost:8402/v1
npx openzoo address    # the burner wallet to fund
```

## Usage

The plugin defaults to the local proxy, which ignores the API key, so it sends the placeholder `sk-openzoo` when none is configured. Models show up automatically:

```bash
llm models | grep openzoo
```

Run a prompt (note: the proxy pays for each completion from its wallet):

```bash
llm -m openzoo/z-ai/glm-5.3-flash "Three names for a pet zebra"
```

Streaming works by default; add `--no-stream` to disable it.

### Hosted gateway

The hosted gateway at `https://api.openzoo.fun/v1` answers HTTP 402 unless the caller pays x402 (which `llm` cannot do by itself) or presents an OpenZoo subscription key (`ozk_live_...`). If you hold one:

```bash
export OPENZOO_API_BASE=https://api.openzoo.fun/v1
llm keys set openzoo        # paste the ozk_live_... key
# or: export OPENZOO_API_KEY=ozk_live_...
```

`OPENZOO_BASE_URL` is still honored as an alias of `OPENZOO_API_BASE`.

### Listing models

The plugin fetches the model catalog from `<base>/models` (free to read) and caches it for one hour. If the local proxy is not running it falls back to the free hosted catalog at `https://api.openzoo.fun/v1/models`, so `llm models` keeps working; completions need the proxy up.

```bash
llm openzoo models            # human-readable list with pricing
llm openzoo models --free     # only free models
llm openzoo models --json     # raw JSON
llm openzoo refresh           # force-refresh the cached catalog
```

## Development

To set up this plugin locally, first checkout the code. Then create a new virtual environment:

```bash
cd llm-openzoo
python -m venv venv
source venv/bin/activate
pip install -e '.[test]' || pip install -e . pytest pytest-httpx
```

Run the tests:

```bash
pytest
```

The live test that hits the real OpenZoo hosted catalog is skipped by default; enable it with:

```bash
OPENZOO_LIVE_TESTS=1 pytest
```
