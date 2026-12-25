import unittest

from edge_watch import scan, units


class EdgeWatchTests(unittest.TestCase):
    def fixture(self, reorg=False):
        calls = []

        def send(_url, req):
            method, params = req["method"], req["params"]
            if method == "eth_chainId":
                return {"result": "0x2105"}
            if method == "eth_getBlockByNumber":
                changed = params[0] != "latest" and reorg
                return {"result": {"number": "0xa", "hash": "b" if changed else "a",
                                   "timestamp": "0x64"}}
            self.assertEqual(params[-1], "0xa")
            data = params[0]["data"][10:]
            amount, fee = int(data[128:192], 16), int(data[192:256], 16)
            calls.append((amount, fee))
            if fee == 100:
                return {"error": {"code": 3}}
            out = 123456789 if amount == 1000000 else 1000002
            return {"result": "0x" + f"{out:064x}" + "0" * 192}

        return send, calls

    def test_quote_exact_intermediate_output(self):
        send, calls = self.fixture()
        row = scan("base", 1000000, 1, send, lambda: 100)
        self.assertEqual(len(row["routes"]), 2)
        self.assertEqual(row["quote_failures"], 4)
        self.assertTrue(all(r["buy_fee"] != r["sell_fee"] for r in row["routes"]))
        self.assertTrue(all(r["after_reserve_usdc_atomic"] == 1 for r in row["routes"]))
        self.assertIn((123456789, 3000), calls)

    def test_reorg_and_stale_rejected(self):
        send, _ = self.fixture(reorg=True)
        with self.assertRaisesRegex(ValueError, "block changed"):
            scan("base", 1000000, 1, send, lambda: 100)
        with self.assertRaisesRegex(ValueError, "freshness"):
            scan("base", 1000000, 1, send, lambda: 176)

    def test_exact_amount(self):
        self.assertEqual(units("0.000001"), 1)
