# Crypto Edge Watch

- Date: 2026-12-24 (local)
- POC: repository maintainer
- TL;DR: Polls five EVM networks for indicative Uniswap V3 fee-tier discrepancies. Outputs JSON to logs and can send Telegram alerts. No wallet or trading access.

The worker compares distinct V3 fee tiers (0.01%, 0.05%, 0.30%) for canonical USDC and the configured wrapped native or ETH asset on Ethereum, Base, Arbitrum, Optimism and Polygon. Polygon uses WETH rather than wrapped POL. Each round trip uses exact input amounts and an explicit block number. Block freshness and hash are rechecked afterward. The cost reserve is an assumption, not measured transaction costs. Results are research leads, not fills or guaranteed profit. This version does not scan other venues, tokens, flash-loan strategies, or non-EVM chains.

```sh
python3 -m unittest discover -s scanners -p test_edge_watch.py
python3 scanners/edge_watch.py --once
akt sdl validate scanners/edge-watch.akash.yaml
```

The SDL runs one continuously polling replica. Only `/healthz` is useful on its public port; 200 means at least one chain had a recent usable quote, not that all five are healthy. Check per-chain JSON logs for failures. The default interval is a 60-second pause after each pass. Shorter-lived opportunities may be missed.

For Telegram, set `EDGE_TELEGRAM_TOKEN` and `EDGE_TELEGRAM_CHAT` as runtime configuration through your deployment's secret handling; do not put real values in source, an image, or chat. Start the bot chat before using it. Without these values leads go to logs only. The outbound alert has a 15-minute in-memory cooldown per chain; restarts reset it, and unconfirmed deliveries are logged without retry.

The manifest references `ghcr.io/toxmon/crypto-edge-watch:0.1.0`. Verify anonymous image pulls before deploying. Review the bid cap and runtime secrets, then deploy from your chosen CLI context. Do not share deployment credentials.
