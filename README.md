<a href="https://fullstacc.fun"><img src="https://fullstacc.fun/hero.svg" alt="FullStacc Radio — Night Shift 24/7. Listen live." width="100%"></a>

▶ **[Listen live — FullStacc Radio 24/7](https://fullstacc.fun)** · [Embed the player](https://fullstacc.fun/embed) · [Stream URL](https://fullstacc.fun/stream)

---

# llm-openzoo (v0.2.1)

[LLM](https://llm.datasette.io/) plugin for [https://aichat.fyi](https://aichat.fyi) (formerly OpenZoo) and [Holosol SuperRPC](https://holosol.xyz).

## Install

```bash
llm install llm-openzoo
```

## Usage

Defaults to `https://aichat.fyi/v1` for AI inference and `https://rpc.holosol.xyz` for Solana JSON-RPC (`https://holosol.xyz/evm/<chain>` for EVM). Set `HOLOSOL_API_KEY=hs_...` (or claim a 50-call free starter key via `POST https://holosol.xyz/api/trial-key` or fund at [https://holosol.xyz/pricing](https://holosol.xyz/pricing)) for metered 4096-token inference and sub-25ms RPC:

```bash
export HOLOSOL_API_KEY=hs_...
llm openzoo models
llm -m openzoo/staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF "Hello!"
```

For `$0` local inference, point `AICHAT_API_BASE` at `uvx qwencoin proxy` (`http://127.0.0.1:4141/v1`).

## License

MIT
