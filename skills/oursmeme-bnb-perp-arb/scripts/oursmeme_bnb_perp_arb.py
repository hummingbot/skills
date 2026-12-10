#!/usr/bin/env python3
"""
Scan OURS (ours.meme) BNB Smart Chain perpetual markets across 11 Pyth Network feeds
for 0.02% (2 bps) OI-balancing & hourly funding carry arbitrage against Hummingbot
CEX connectors, and build deterministic non-custodial EVM calldata.

Standard library only (Python 3.10+). No API key required for OURS queries.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.request

SUPPORTED_FEEDS = (
    "BTC",
    "ETH",
    "XAU",
    "XAG",
    "BNB",
    "SOL",
    "XRP",
    "DOGE",
    "HYPE",
    "TRX",
    "PYTH",
)


def load_env() -> None:
    for path in ["hummingbot-api/.env", os.path.expanduser("~/.hummingbot/.env"), ".env"]:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key, value = line.split("=", 1)
                        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            break


def get_config() -> dict[str, str]:
    load_env()
    return {
        "ours_api_url": os.environ.get("OURSMEME_API_URL", "https://devapi.ours.meme").rstrip("/"),
        "hb_api_url": os.environ.get("HUMMINGBOT_API_URL", "http://localhost:8000").rstrip("/"),
        "hb_user": os.environ.get("API_USER", "admin"),
        "hb_pass": os.environ.get("API_PASS", "admin"),
    }


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> Any:
    hdrs = dict(headers or {})
    encoded = json.dumps(payload).encode("utf-8") if payload is not None else None
    if payload is not None:
        hdrs.setdefault("Content-Type", "application/json")

    try:
        req = urllib.request.Request(url, data=encoded, headers=hdrs, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc
    except Exception as exc:
        # Fallback to system curl only when local Python lacks linked OpenSSL for HTTPS
        if url.startswith("https://"):
            cmd = ["curl", "-sS", "--max-time", str(timeout), "-X", method, url]
            for k, v in hdrs.items():
                cmd.extend(["-H", f"{k}: {v}"])
            if payload is not None:
                cmd.extend(["-d", json.dumps(payload)])
            proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
            if proc.returncode == 0 and proc.stdout.strip():
                return json.loads(proc.stdout)
        raise RuntimeError(f"Request to {url} failed: {exc}") from exc


def ours_tool(api_base_url: str, tool_name: str, payload: dict[str, Any]) -> Any:
    clean = {k: v for k, v in payload.items() if v is not None}
    body = _http_json(f"{api_base_url}/api/agent/tools/{tool_name}", method="POST", payload=clean)
    if body.get("code") != 0:
        raise RuntimeError(f"OURS {tool_name} failed ({body.get('code')}): {body.get('msg')}")
    return body["data"]


def hb_api_request(cfg: dict[str, str], method: str, endpoint: str, payload: dict[str, Any] | None = None) -> Any:
    creds = base64.b64encode(f"{cfg['hb_user']}:{cfg['hb_pass']}".encode("utf-8")).decode("utf-8")
    return _http_json(
        f"{cfg['hb_api_url']}{endpoint}",
        method=method,
        payload=payload,
        headers={"Authorization": f"Basic {creds}"},
        timeout=10,
    )


def fetch_hb_cex_reference_prices(
    cfg: dict[str, str],
    underlyings: set[str],
    connector_filter: list[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Optional lookup against local Hummingbot API (/market-data/prices)."""
    prices_by_under: dict[str, list[dict[str, Any]]] = {u: [] for u in underlyings}
    connectors = connector_filter
    if not connectors:
        try:
            raw_conns = hb_api_request(cfg, "GET", "/connectors/")
            if isinstance(raw_conns, list):
                connectors = [
                    c
                    for c in raw_conns
                    if any(tag in c for tag in ("binance", "okx", "bybit", "hyperliquid", "gate", "bitget"))
                ][:6]
        except RuntimeError as exc:
            print(f"Note: Hummingbot API not reachable at {cfg['hb_api_url']} ({exc}); showing OURS data only.", file=sys.stderr)
            return prices_by_under

    for conn in connectors or []:
        candidate_pairs = [f"{u}-USDT" for u in underlyings] + [f"{u}-USDC" for u in underlyings]
        try:
            res = hb_api_request(
                cfg,
                "POST",
                "/market-data/prices",
                {"connector_name": conn, "trading_pairs": candidate_pairs},
            )
            price_map = res.get("prices", res) if isinstance(res, dict) else {}
            for pair, val in price_map.items():
                if val is None:
                    continue
                base = pair.split("-")[0].upper()
                if base in prices_by_under and float(val) > 0:
                    prices_by_under[base].append({"connector": conn, "pair": pair, "price": float(val)})
        except RuntimeError:
            continue
    return prices_by_under


def cmd_scan(args: argparse.Namespace) -> int:
    cfg = get_config()
    api_url = (args.api_url or cfg["ours_api_url"]).rstrip("/")
    under = args.under.upper() if args.under else None
    if under and under not in SUPPORTED_FEEDS:
        print(f"Unsupported --under '{under}'. Choose from: {', '.join(SUPPORTED_FEEDS)}", file=sys.stderr)
        return 1

    data = ours_tool(
        api_url,
        "list_markets",
        {
            "under": under,
            "coinMargined": args.coin_margined,
            "sort": "vol24h",
            "order": "desc",
            "limit": args.limit,
            "officialOnly": False,
        },
    )
    markets = data.get("markets", [])
    opportunities: list[dict[str, Any]] = []

    for m in markets:
        pool = float(m.get("pool") or 0.0)
        oi = float(m.get("oi") or 0.0)
        long_pct = float(m.get("longPct") or 50.0)
        skew = abs(long_pct - 50.0)
        if pool < args.min_pool or oi <= 0 or skew < args.min_skew:
            continue

        minority_side = "long" if long_pct < 50.0 else "short"
        cex_hedge_side = "short" if minority_side == "long" else "long"
        funding_hourly = float(m.get("fundingHourly") or 0.0)
        signed_funding = funding_hourly if minority_side == "short" else -funding_hourly
        borrow_hourly = float(m.get("borrowHourlyShort" if minority_side == "short" else "borrowHourlyLong") or 0.0)
        net_hourly_pct = signed_funding - borrow_hourly

        opportunities.append(
            {
                "marketAddress": m.get("address"),
                "symbol": m.get("sym"),
                "underlying": m.get("under"),
                "poolUsdc": pool,
                "openInterestUsd": oi,
                "longOiPct": long_pct,
                "oiSkewPct": round(skew, 2),
                "oursMinoritySide": minority_side,
                "oursEntryFeeBps": 2.0,
                "oursStandardFeeBps": 3.5,
                "profitHaircutPct": 0.0,
                "cexHedgeSide": cex_hedge_side,
                "netHourlyCarryPct": round(net_hourly_pct, 6),
                "annualizedCarryPct": round(net_hourly_pct * 24.0 * 365.0, 2),
            }
        )

    opportunities.sort(key=lambda x: (x["netHourlyCarryPct"], x["oiSkewPct"]), reverse=True)

    if args.compare_cex and opportunities:
        top_unders = {str(item["underlying"]).upper() for item in opportunities[:8]}
        conn_filter = [c.strip() for c in args.connectors.split(",") if c.strip()] if args.connectors else None
        cex_map = fetch_hb_cex_reference_prices(cfg, top_unders, conn_filter)
        for item in opportunities[:8]:
            try:
                quote = ours_tool(api_url, "get_price", {"market": item["marketAddress"]})
                ours_px = float(quote.get("price") or quote.get("markPrice") or 0.0)
                item["oursPythPrice"] = ours_px
            except RuntimeError:
                ours_px = 0.0
            refs = cex_map.get(str(item["underlying"]).upper(), [])
            if refs and ours_px > 0:
                best = refs[0]
                basis_bps = ((ours_px - best["price"]) / best["price"]) * 10000.0
                item["cexReference"] = {
                    "connector": best["connector"],
                    "pair": best["pair"],
                    "price": best["price"],
                    "basisBps": round(basis_bps, 2),
                }

    if args.json:
        print(json.dumps({"apiBaseUrl": api_url, "count": len(opportunities), "opportunities": opportunities}, indent=2))
        return 0

    print("================================================================================")
    print("  OURS (ours.meme) BNB Chain 2-bps OI-Balancing Scanner")
    print(f"  API: {api_url} | Min Skew: {args.min_skew:.1f}% | Min Pool: ${args.min_pool:,.0f}")
    print("================================================================================\n")

    if not opportunities:
        print("  No OI-imbalanced markets matched the current filters.")
        return 0

    print("  Symbol     Feed   Pool USDC     Long OI   OURS 2-bps Leg  CEX Hedge   Net Carry/hr   Market Address")
    print("  ---------- ------ ------------- --------- --------------- ----------- -------------- ------------------------------------------")
    for op in opportunities[:15]:
        leg = f"{op['oursMinoritySide'].upper():<5} @ 2 bps"
        print(
            f"  {str(op['symbol']):<10} {str(op['underlying']):<6} "
            f"${op['poolUsdc']:>11,.0f} {op['longOiPct']:>8.1f}%  "
            f"{leg:<15} {op['cexHedgeSide'].upper():<11} "
            f"{op['netHourlyCarryPct']:+.4f}%/hr   {op['marketAddress']}"
        )
        if "cexReference" in op:
            ref = op["cexReference"]
            print(
                f"             -> Pyth: ${op.get('oursPythPrice', 0):,.4f} vs {ref['connector']} ({ref['pair']}): "
                f"${ref['price']:,.4f} | Basis: {ref['basisBps']:+.2f} bps"
            )
    return 0


def cmd_calldata(args: argparse.Namespace) -> int:
    cfg = get_config()
    api_url = (args.api_url or cfg["ours_api_url"]).rstrip("/")

    if args.action == "open":
        if not args.market:
            print("--market is required for --action open", file=sys.stderr)
            return 1
        res = ours_tool(
            api_url,
            "build_open_position",
            {
                "account": args.account,
                "market": args.market,
                "side": args.side,
                "collateralUsdc": args.collateral,
                "leverage": args.leverage,
                "slippagePct": args.slippage_pct,
                "agent": args.agent,
            },
        )
    elif args.action == "close":
        if not args.market:
            print("--market is required for --action close", file=sys.stderr)
            return 1
        res = ours_tool(
            api_url,
            "build_close_position",
            {
                "account": args.account,
                "market": args.market,
                "side": args.side,
                "sizePct": args.size_pct,
                "slippagePct": args.slippage_pct,
                "agent": args.agent,
            },
        )
    elif args.action == "deposit-lp":
        if not args.market:
            print("--market is required for --action deposit-lp", file=sys.stderr)
            return 1
        res = ours_tool(
            api_url,
            "build_deposit_lp",
            {
                "account": args.account,
                "market": args.market,
                "usdc": args.collateral,
            },
        )
    elif args.action == "authorize-agent":
        if not args.agent:
            print("--agent is required for --action authorize-agent", file=sys.stderr)
            return 1
        res = ours_tool(
            api_url,
            "build_agent_authorize",
            {
                "account": args.account,
                "agent": args.agent,
                "maxActions": args.max_actions,
                "days": args.days,
                "usdcBudget": args.usdc_budget,
                "gasBudgetBnb": 0.05,
                "topUpPerActionBnb": 0.003,
                "seedAgentBnb": 0.01,
            },
        )
    else:
        print(f"Unknown action: {args.action}", file=sys.stderr)
        return 1

    print(json.dumps(res, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OURS (ours.meme) BNB Smart Chain 2-bps OI-Balancing & Calldata Builder"
    )
    parser.add_argument("--api-url", help="Override OURSMEME_API_URL (default: https://devapi.ours.meme)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan 11 Pyth feeds for 0.02%% (2 bps) OI-balancing arbitrage")
    p_scan.add_argument("--under", help=f"Filter by Pyth feed ({', '.join(SUPPORTED_FEEDS)})")
    p_scan.add_argument("--min-skew", type=float, default=5.0, help="Minimum |longPct - 50%%| skew (default: 5.0)")
    p_scan.add_argument("--min-pool", type=float, default=10000.0, help="Minimum pool USDC liquidity (default: 10000)")
    p_scan.add_argument("--limit", type=int, default=50, help="Max markets fetched (default: 50)")
    p_scan.add_argument("--coin-margined", action="store_true", help="Scan isolated Meme token-margined pools")
    p_scan.add_argument("--compare-cex", action="store_true", help="Compare against Hummingbot API CEX prices")
    p_scan.add_argument("--connectors", help="Comma-separated Hummingbot connectors for --compare-cex")
    p_scan.add_argument("--json", action="store_true", help="Output machine-readable JSON")

    p_cd = sub.add_parser("calldata", help="Build non-custodial EVM calldata for OURS hedge or 0-lockup LP actions")
    p_cd.add_argument("--action", choices=["open", "close", "deposit-lp", "authorize-agent"], required=True)
    p_cd.add_argument("--account", required=True, help="Master EVM wallet address (receives all settled PnL)")
    p_cd.add_argument("--agent", help="Optional SubaccountRouter bounded hot session key address")
    p_cd.add_argument("--market", help="Target OURS perpetual market contract address")
    p_cd.add_argument("--side", choices=["long", "short"], default="short", help="Position side (default: short)")
    p_cd.add_argument("--collateral", type=float, default=100.0, help="USDC collateral or LP deposit amount")
    p_cd.add_argument("--leverage", type=float, default=5.0, help="Position leverage (default: 5.0)")
    p_cd.add_argument("--size-pct", type=float, default=100.0, help="Close percentage 1-100 (default: 100)")
    p_cd.add_argument("--slippage-pct", type=float, default=0.3, help="Max slippage percent (default: 0.3)")
    p_cd.add_argument("--max-actions", type=int, default=500, help="SubaccountRouter maxActions bound")
    p_cd.add_argument("--days", type=int, default=7, help="SubaccountRouter expiry in days")
    p_cd.add_argument("--usdc-budget", type=float, default=10000.0, help="SubaccountRouter USDC margin cap")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "scan":
        return cmd_scan(args)
    if args.command == "calldata":
        return cmd_calldata(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
