# Changelog

## 0.1.1 (2026-12-14)

- Backwards-compatible `0.1.x` patch release over live `0.1.0`: default AI inference base (`DEFAULT_API_BASE`, `HOSTED_API_BASE`) updated to `https://aichat.fyi/v1` (overridable via `AICHAT_API_BASE` or `OPENZOO_API_BASE`).
- Added Holosol SuperRPC defaults: Solana RPC defaults to `https://rpc.holosol.xyz` (`SOLANA_RPC_URL` / `HOLOSOL_API_KEY` -> `https://holosol.xyz/s/<key>` overrides) and EVM RPC defaults to `https://holosol.xyz/evm/<chain>`.
- Added `HOLOSOL_API_KEY` (`hs_*`) and `AICHAT_API_KEY` recognition in `OpenZooChat` / `OpenZooAsyncChat`.
- Added lazy 1-call `POST https://holosol.xyz/api/trial-key` starter key bootstrap triggered only on runtime `HTTP 402` (never on install or import), with direct cached trial-key routing on Calls 2..50.
- Added process-level sticky public-RPC fallback latch (`15m` TTL): if trial claim fails or returns `HTTP 402` exhausted, subsequent calls route directly to `https://api.mainnet-beta.solana.com` with `0` extra `402` round trips to `https://rpc.holosol.xyz`.
