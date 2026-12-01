from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.library import ProductLibrary
from src.pipeline import audit_sku
from src.sources.base import EvidenceType, Sku


def _sku(**overrides) -> Sku:
    base = dict(
        platform="jd",
        sku_id="100012043978",
        title="金沙河 100%荞麦刀削面 1kg",
        price=16.9,
        spec="1kg",
        ingredient_text="配料：荞麦粉、饮用水",
        evidence_type=EvidenceType.A,
        url="https://item.jd.com/100012043978.html",
        evidence_note="详情页配料表",
    )
    base.update(overrides)
    return Sku(**base)


class LibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.db = Path(self._dir.name) / "library.sqlite3"
        self.lib = ProductLibrary(self.db)

    def tearDown(self) -> None:
        self.lib.close()
        self._dir.cleanup()

    def test_pass_with_trusted_evidence_is_listed(self) -> None:
        written = self.lib.record_result(audit_sku(_sku(), "medical-medium", "level_3"))
        self.assertTrue(written["verified"])
        rows = self.lib.find(verdict="PASS")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://item.jd.com/100012043978.html")
        self.assertEqual(len(self.lib.verified()), 1)

    def test_untrusted_evidence_stays_unverified(self) -> None:
        title_only = _sku(ingredient_text="", evidence_type=EvidenceType.D)
        self.lib.record_result(audit_sku(title_only, "medical-medium", "level_1"))
        self.assertEqual(self.lib.verified(), [])
        rows = self.lib.find(verdict="UNVERIFIED")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["evidence_type"], "D")

    def test_same_sku_two_presets_coexist(self) -> None:
        self.lib.record_result(audit_sku(_sku(), "medical-medium", "level_1"))
        self.lib.record_result(audit_sku(_sku(), "gluten-free"))
        self.assertEqual(len(self.lib.find(preset="medical-medium")), 1)
        self.assertEqual(len(self.lib.find(preset="gluten-free")), 1)
        latest = self.lib.lookup("jd", "100012043978")
        self.assertEqual(latest["verdict"], "PASS")
        # 不带 preset 回查时取最近一条判定，不丢另一个预设的结论
        self.assertEqual(latest["preset"], "gluten-free")

    def test_ingredient_change_without_reaudit_flags_stale(self) -> None:
        self.lib.record_result(audit_sku(_sku(), "medical-medium", "level_1"))
        # 商家改了配料表，只抓到新原文、还没重判
        self.lib.record_product(
            "jd", "100012043978",
            title="金沙河 100%荞麦刀削面 1kg",
            ingredient_text="配料：荞麦粉、小麦粉、饮用水",
            evidence_type="A",
        )
        row = self.lib.lookup("jd", "100012043978")
        self.assertEqual(row["verdict"], "PASS")     # 旧结论还在
        self.assertTrue(row["stale_audit"])          # 但已标记需要重判
        self.assertEqual(len(self.lib.stale(hours=1)), 1)

    def test_price_history_is_append_only(self) -> None:
        self.lib.record_result(audit_sku(_sku(price=16.9), "medical-medium", "level_1"))
        self.lib.record_result(audit_sku(_sku(price=18.5), "medical-medium", "level_1"))
        history = self.lib.price_history("jd", "100012043978")
        self.assertEqual(len(history), 2)
        self.assertEqual(history[-1]["price"], 18.5)
        self.assertAlmostEqual(history[-1]["price_per_500g"], 9.25)
        self.assertEqual(self.lib.lookup("jd", "100012043978")["price"], 18.5)

    def test_keyword_matches_title_and_ingredients(self) -> None:
        self.lib.record_result(audit_sku(_sku(), "medical-medium", "level_1"))
        self.assertEqual(len(self.lib.find("荞麦")), 1)
        self.assertEqual(len(self.lib.find("金沙河")), 1)
        self.assertEqual(self.lib.find("方便面"), [])

    def test_export_csv_roundtrip(self) -> None:
        self.lib.record_result(audit_sku(_sku(), "medical-medium", "level_1"))
        out = Path(self._dir.name) / "清单.csv"
        count = self.lib.export_csv(out, verdict="PASS")
        self.assertEqual(count, 1)
        text = out.read_text(encoding="utf-8-sig")
        self.assertIn("链接", text.splitlines()[0])
        self.assertIn("item.jd.com", text)

    def test_stats_counts(self) -> None:
        self.lib.record_result(audit_sku(_sku(), "medical-medium", "level_1"))
        self.lib.record_result(
            audit_sku(_sku(sku_id="2", ingredient_text="配料：小麦粉", title="小麦面条"), "gluten-free")
        )
        stats = self.lib.stats()
        self.assertEqual(stats["products"], 2)
        self.assertEqual(stats["trusted_evidence"], 2)
        self.assertEqual(stats["by_platform"], {"jd": 2})
        self.assertEqual(stats["price_points"], 2)

    def test_ingest_many_counts_verdicts(self) -> None:
        results = [
            audit_sku(_sku(), "medical-medium", "level_1"),
            audit_sku(_sku(sku_id="2", ingredient_text="配料：小麦粉", title="小麦面条"), "gluten-free"),
            audit_sku(_sku(sku_id="3", ingredient_text="", title="标题党"), "clean-label"),
        ]
        counts = self.lib.ingest_many(results)
        self.assertEqual(counts["PASS"], 1)
        self.assertEqual(counts["FAIL"], 1)
        self.assertEqual(counts["UNVERIFIED"], 1)

    def test_cli_add_reads_pipeline_json(self) -> None:
        payload = {"results": [audit_sku(_sku(), "medical-medium", "level_1")]}
        path = Path(self._dir.name) / "results.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        from src.library_cli import main

        self.assertEqual(main(["--db", str(self.db), "add", str(path)]), 0)
        self.assertEqual(len(self.lib.find(verdict="PASS")), 1)


if __name__ == "__main__":
    unittest.main()
