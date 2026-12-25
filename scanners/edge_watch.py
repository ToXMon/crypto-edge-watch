"""Monitor pinned-block V3 fee-tier discrepancies; never submit transactions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.request import Request, build_opener

from social_leads import NoRedirect

# WETH and canonical USDC for each chain, plus the deployment's V3 QuoterV2.
CHAINS = {
    "ethereum": (1, "https://ethereum-rpc.publicnode.com", "C02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2", "A0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", "61fFE014bA17989E743c5F6cB21bF9697530B21e"),
    "base": (8453, "https://mainnet.base.org", "4200000000000000000000000000000000000006", "833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "3d4e44Eb1374240CE5F1B871ab261CD16335B76a"),
    "arbitrum": (42161, "https://arb1.arbitrum.io/rpc", "82aF49447D8a07e3bd95BD0d56f35241523fBab1", "af88d065e77c8cC2239327C5EDb3A432268e5831", "61fFE014bA17989E743c5F6cB21bF9697530B21e"),
    "optimism": (10, "https://mainnet.optimism.io", "4200000000000000000000000000000000000006", "0b2C639c533813f4Aa9D7837CAf62653d097Ff85", "61fFE014bA17989E743c5F6cB21bF9697530B21e"),
    "polygon": (137, "https://polygon-bor-rpc.publicnode.com", "7ceB23fD6bC0adD59E62ac25578270cFf1b9f619", "3c499c542cEF5E3811e1192ce70d8cC03d5c3359", "61fFE014bA17989E743c5F6cB21bF9697530B21e"),
}
FEES = (100, 500, 3000)
ERRORS = (ValueError, TypeError, KeyError, OSError, RuntimeError)
MICRO = 1_000_000


def request(url, data):
    req = Request(url, json.dumps(data).encode(), {
        "Content-Type": "application/json", "User-Agent": "ToolkitEdgeWatch/1.0",
    })
    with build_opener(NoRedirect()).open(req, timeout=4) as response:
        raw = response.read(250_001)
    if len(raw) > 250_000:
        raise ValueError("oversized response")
    return json.loads(raw)


def calldata(token_in, token_out, amount, fee):
    # quoteExactInputSingle((address,address,uint256,uint24,uint160))
    return "0xc6a5026a" + token_in.zfill(64) + token_out.zfill(64) + f"{amount:064x}{fee:064x}{0:064x}"


def scan(name, amount, reserve, send=request, clock=time.time):
    chain, url, weth, usdc, quoter = CHAINS[name]

    def rpc(method, params):
        result = send(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        return result["result"]

    def quote(token_in, token_out, size, fee, block):
        result = rpc("eth_call", [{"to": "0x" + quoter,
                                  "data": calldata(token_in, token_out, size, fee)}, block])
        if not isinstance(result, str) or not result.startswith("0x") or len(result) != 258:
            raise ValueError("unexpected QuoterV2 response")
        out = int(result[2:66], 16)
        if out <= 0:
            raise ValueError("empty quote")
        return out

    if int(rpc("eth_chainId", []), 16) != chain:
        raise ValueError("wrong chain")
    block = rpc("eth_getBlockByNumber", ["latest", False])
    number, block_hash = block["number"], block["hash"]

    def fresh():
        if not -5 <= clock() - int(block["timestamp"], 16) <= 75:
            raise ValueError("block outside freshness window")

    fresh()
    rows, errors = [], 0
    for buy_fee in FEES:
        try:
            bought = quote(usdc, weth, amount, buy_fee, number)
        except ERRORS:
            errors += len(FEES) - 1
            continue
        for sell_fee in FEES:
            if buy_fee == sell_fee:
                continue  # A same-pool pre-state quote cannot model the second leg.
            try:
                returned = quote(weth, usdc, bought, sell_fee, number)
            except ERRORS:
                errors += 1
                continue
            rows.append({"buy_fee": buy_fee, "sell_fee": sell_fee, "in_usdc_atomic": amount,
                         "out_usdc_atomic": returned, "intermediate_weth_atomic": bought,
                         "after_reserve_usdc_atomic": returned - amount - reserve})
    if rpc("eth_getBlockByNumber", [number, False])["hash"] != block_hash:
        raise ValueError("block changed")
    fresh()
    return {"chain": name, "block": int(number, 16), "block_hash": block_hash,
            "block_timestamp": int(block["timestamp"], 16), "quote_failures": errors,
            "reserve_usdc_atomic": reserve, "routes": rows}


def safe_scan(name, amount, reserve):
    try:
        return scan(name, amount, reserve)
    except ERRORS as exc:
        return {"chain": name, "status": "unavailable", "error": type(exc).__name__}


def units(value):
    try:
        x = Decimal(value)
        if not x.is_finite() or not 0 < x <= 100_000 or x * MICRO != (x * MICRO).to_integral_value():
            raise ValueError
        return int(x * MICRO)
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError("use a positive USDC amount up to 100000 with at most 6 decimals")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--chains", nargs="+", choices=CHAINS, default=list(CHAINS))
    p.add_argument("--size", type=units, default=1_000 * MICRO)
    p.add_argument("--reserve", type=units, default=10 * MICRO,
                   help="Illustrative USDC cost reserve, not measured execution cost")
    p.add_argument("--interval", type=int, default=60)
    p.add_argument("--once", action="store_true")
    p.add_argument("--health-port", type=int)
    args = p.parse_args()
    last_healthy = None

    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/healthz":
                status = 404
            else:
                status = 200 if last_healthy is not None and (
                    time.monotonic() - last_healthy < args.interval + 90
                ) else 503
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args):
            pass
    if args.interval < 30 or len(set(args.chains)) != len(args.chains):
        p.error("interval must be at least 30 seconds; select unique chains")
    token, chat = os.environ.get("EDGE_TELEGRAM_TOKEN"), os.environ.get("EDGE_TELEGRAM_CHAT")
    if bool(token) != bool(chat):
        p.error("configure both Telegram variables or neither")
    if args.health_port is not None:
        if not 1 <= args.health_port <= 65535:
            p.error("invalid health port")
        server = ThreadingHTTPServer(("0.0.0.0", args.health_port), HealthHandler)
        Thread(target=server.serve_forever, daemon=True).start()
    next_alert = {}
    with ThreadPoolExecutor(max_workers=len(args.chains)) as pool:
        while True:
            for batch in pool.map(lambda name: safe_scan(name, args.size, args.reserve), args.chains):
                if batch.get("routes"):
                    last_healthy = time.monotonic()
                print(json.dumps(batch), flush=True)
                qualifying = [r for r in batch.get("routes", []) if r["after_reserve_usdc_atomic"] > 0]
                if not qualifying:
                    continue
                chain = batch["chain"]
                if time.monotonic() < next_alert.get(chain, 0):
                    continue
                route = max(qualifying, key=lambda r: r["after_reserve_usdc_atomic"])
                delta = Decimal(route["after_reserve_usdc_atomic"]) / MICRO
                text = (f"Research lead only: {chain} block {batch['block']} WETH/USDC "
                        f"V3 tiers {route['buy_fee']}→{route['sell_fee']}; "
                        f"{delta} USDC above assumed cost reserve. No fill or net-profit guarantee.")
                next_alert[chain] = time.monotonic() + 900
                print(json.dumps({"event": "research_lead", "message": text, "route": route}), flush=True)
                if token:
                    try:
                        delivery = request(f"https://api.telegram.org/bot{token}/sendMessage",
                                           {"chat_id": chat, "text": text})
                        if not delivery.get("ok"):
                            raise ValueError("unconfirmed delivery")
                    except ERRORS:
                        print('{"event":"telegram_delivery_unconfirmed"}', flush=True)
            if args.once:
                break
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
