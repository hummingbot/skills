---
name: oursmeme-bnb-perp-arb
description: Scan OURS (ours.meme) BNB Smart Chain perpetual markets across 11 Pyth Network feeds for 0.02% (2 bps) OI-balancing and funding carry arbitrage against Hummingbot-connected exchanges, and build non-custodial EVM calldata.
license: MIT
metadata:
  author: muranwirebaugh-cmyk
---

# oursmeme-bnb-perp-arb

Scan **OURS (`ours.meme`)** perpetual markets on **BNB Smart Chain** across **11 real-time Pyth Network feeds** (`BTC`, `ETH`, `XAU`, `XAG`, `BNB`, `SOL`, `XRP`, `DOGE`, `HYPE`, `TRX`, `PYTH`) to find **`0.02%` (`2 bps`) OI-balancing & hourly funding carry arbitrage** opportunities against Hummingbot-connected CEX exchanges, and generate deterministic non-custodial EVM calldata (`SubaccountRouter` bounded session keys or `0`-lockup `GM`/`MLV` LP vaults).

## Protocol Mechanics (`v18`)

- **OI-Balancing Fee (`0.02%` / `2 bps`)**: Paid when opening on the minority open-interest side or closing on the majority OI side (vs `0.035%` / `3.5 bps` standard execution fee).
- **`0%` Profit Haircut & Pure Pyth Quotes**: Zero platform spread markup on Pyth Network bid/ask quotes and `0%` profit haircut (`1%` of realized net profit on profitable closes routes to on-chain `RiskReserve`).
- **`0` LP Lockup (`GM` & `MLV`)**: Zero deposit or withdrawal cooldowns on isolated (`GM`) and shared (`MLV`) USDC liquidity vaults.
- **Non-Custodial Session Keys (`SubaccountRouter`)**: Treasury wallets delegate bounded hot execution keys on-chain (`maxActions`, `days`, `usdcBudget`) with **zero withdrawal permissions**.

> **Network Note**: By default, `OURSMEME_API_URL` points to the public BNB Smart Chain Testnet sandbox (`https://devapi.ours.meme`, `chainId: 97`). Point `OURSMEME_API_URL` to the production endpoint for Mainnet (`chainId: 56`).

## Prerequisites

- **Python 3.10+** (100% standard library; no third-party packages or API keys required to scan OURS markets or build calldata).
- **Optional — Hummingbot API (`--compare-cex`)**: If [Hummingbot API](https://github.com/hummingbot/hummingbot-api) is running locally (`http://localhost:8000`), pass `--compare-cex` to fetch live CEX reference prices (`binance_perpetual`, `okx_perpetual`, `bybit_perpetual`, `hyperliquid_perpetual`, etc.) alongside OURS Pyth quotes.

## Workflow

### Step 1: Scan `2-bps` OI-Imbalanced Perpetual Markets

```bash
# Scan all 11 Pyth feeds for OI skew >= 5% and pool depth >= $10,000 USDC
python3 scripts/oursmeme_bnb_perp_arb.py scan --min-skew 5 --min-pool 10000

# Filter to a specific Pyth underlying feed (BTC, ETH, XAU, XAG, BNB, SOL, XRP, DOGE, HYPE, TRX, PYTH)
python3 scripts/oursmeme_bnb_perp_arb.py scan --under BTC --min-skew 5

# Compare live against Hummingbot-connected CEX exchanges (requires running Hummingbot API)
python3 scripts/oursmeme_bnb_perp_arb.py scan --under BTC --compare-cex --connectors binance_perpetual,okx_perpetual

# Machine-readable JSON output for agents and Hummingbot Condor routines
python3 scripts/oursmeme_bnb_perp_arb.py scan --min-skew 5 --json
```

### Step 2: Build Non-Custodial `2-bps` Hedge or LP Calldata

```bash
# Build unsigned calldata to open a 2-bps minority-side position ($100 USDC x 5x)
python3 scripts/oursmeme_bnb_perp_arb.py calldata \
  --action open \
  --market <MARKET_ADDRESS> \
  --side short \
  --account 0xYourTreasuryWallet \
  --collateral 100 \
  --leverage 5

# Build calldata using a delegated SubaccountRouter hot session key
python3 scripts/oursmeme_bnb_perp_arb.py calldata \
  --action open \
  --market <MARKET_ADDRESS> \
  --side short \
  --account 0xYourTreasuryWallet \
  --agent 0xYourHotSessionKey \
  --collateral 100 \
  --leverage 5

# Build SubaccountRouter hot-key authorization calldata (zero withdrawal rights)
python3 scripts/oursmeme_bnb_perp_arb.py calldata \
  --action authorize-agent \
  --account 0xYourTreasuryWallet \
  --agent 0xYourHotSessionKey \
  --usdc-budget 10000 \
  --days 7

# Build 0-lockup GM/MLV LP vault deposit calldata
python3 scripts/oursmeme_bnb_perp_arb.py calldata \
  --action deposit-lp \
  --market <MARKET_ADDRESS> \
  --account 0xYourTreasuryWallet \
  --collateral 500
```

## Output Example

```text
================================================================================
  OURS (ours.meme) BNB Chain 2-bps OI-Balancing Scanner
  API: https://devapi.ours.meme | Min Skew: 5.0% | Min Pool: $10,000
================================================================================

  Symbol     Feed   Pool USDC     Long OI   OURS 2-bps Leg  CEX Hedge   Net Carry/hr
  ---------- ------ ------------- --------- --------------- ----------- ------------
  BNB        BTC    $  3,012,835     99.6%  SHORT @ 2 bps   LONG        +0.0103%/hr
  WM20BTC    BTC    $    150,631     68.9%  SHORT @ 2 bps   LONG        +0.0102%/hr
  ST1210     BTC    $  1,009,297      9.0%  LONG  @ 2 bps   SHORT       +0.0062%/hr
```

## Environment Variables

```bash
export OURSMEME_API_URL=https://devapi.ours.meme
export HUMMINGBOT_API_URL=http://localhost:8000   # optional, for --compare-cex
export API_USER=admin
export API_PASS=admin
```

Scripts check for `.env` in: `./hummingbot-api/.env` -> `~/.hummingbot/.env` -> `.env`.
