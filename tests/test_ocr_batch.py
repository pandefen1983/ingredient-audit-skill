from __future__ import annotations

import unittest

from src.ocr_batch import render_markdown, run_batch

PASS_TEXT = "配料表：荞麦粉、饮用水\n净含量：1000克"
FAIL_TEXT = "配料表：小麦粉、荞麦粉、饮用水\n净含量：1kg"
GARBAGE = "配料表：���、���\n"


class BatchTests(unittest.TestCase):
    def entries(self):
        return [
            {
                "sku": "a",
                "name": "金沙河 100%荞麦刀削面",
                "text": PASS_TEXT,
                "price": 16.9,
                "spec": "1000g",
                "evidence": "evidence/a.jpg",
            },
            {"sku": "b", "name": "白象 荞麦挂面", "text": FAIL_TEXT},
            {"sku": "c", "name": "某牌 荞麦面", "text": GARBAGE},
            {"sku": "d", "name": "赴谷 有机纯荞麦扁面", "text": PASS_TEXT, "price": 12.9, "spec": "200g"},
        ]

    def test_groups_split_three_ways(self):
        result = run_batch(self.entries(), state={"skus": {}, "platform_days": {}})
        self.assertEqual(len(result["groups"]["A"]), 2)
        self.assertEqual(len(result["groups"]["不合格"]), 1)
        self.assertEqual(len(result["groups"]["B+"]), 1)

    def test_qualified_sorted_by_unit_price(self):
        result = run_batch(self.entries(), state={"skus": {}, "platform_days": {}})
        prices = [r["price_per_500g"] for r in result["groups"]["A"]]
        self.assertEqual(prices, sorted(prices))
        self.assertEqual(result["groups"]["A"][0]["name"], "金沙河 100%荞麦刀削面")

    def test_disqualified_never_in_qualified(self):
        result = run_batch(self.entries(), state={"skus": {}, "platform_days": {}})
        names = [r["name"] for r in result["groups"]["A"]]
        self.assertNotIn("白象 荞麦挂面", names)

    def test_price_computed_from_spec(self):
        result = run_batch(
            [{"sku": "x", "name": "X", "text": PASS_TEXT, "price": 16.9, "spec": "1000g"}],
            state={"skus": {}, "platform_days": {}},
        )
        self.assertAlmostEqual(result["rows"][0]["price_per_500g"], 8.45, places=2)

    def test_missing_price_kept_but_marked(self):
        result = run_batch(
            [{"sku": "y", "name": "Y", "text": PASS_TEXT}],
            state={"skus": {}, "platform_days": {}},
        )
        self.assertIsNone(result["rows"][0]["price_per_500g"])

    def test_state_persisted_for_every_sku(self):
        state = {"skus": {}, "platform_days": {}}
        run_batch(self.entries(), state=state)
        self.assertEqual(set(state["skus"]), {"a", "b", "c", "d"})
        self.assertEqual(state["skus"]["a"]["level"], "A")
        self.assertEqual(state["skus"]["b"]["level"], "不合格")

    def test_markdown_has_three_sections(self):
        result = run_batch(self.entries(), state={"skus": {}, "platform_days": {}})
        md = render_markdown(result, "medical-medium", "level_3")
        self.assertIn("## 合格", md)
        self.assertIn("## 待复核", md)
        self.assertIn("## 不合格", md)
        self.assertIn("金沙河", md)

    def test_empty_batch(self):
        result = run_batch([], state={"skus": {}, "platform_days": {}})
        self.assertEqual(result["count"], 0)
        md = render_markdown(result, "medical-medium", "level_3")
        self.assertIn("本轮无", md)


if __name__ == "__main__":
    unittest.main()
