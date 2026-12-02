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


class ScanDirTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content):
        path = self.root / name
        if name.lower().endswith((".jpg", ".png")):
            path.write_bytes(content.encode("utf-8"))
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def scan(self):
        from src.ocr_batch import scan_dir

        return scan_dir(self.root)

    def test_pairs_image_and_text_by_stem(self):
        self.write("jinshahe.jpg", "fake-image")
        self.write("jinshahe.txt", PASS_TEXT)
        scanned = self.scan()
        self.assertEqual(len(scanned["entries"]), 1)
        entry = scanned["entries"][0]
        self.assertEqual(entry["sku"], "jinshahe")
        self.assertTrue(entry["evidence"].endswith("jinshahe.jpg"))
        self.assertTrue(entry["text_file"].endswith("jinshahe.txt"))
        self.assertEqual(scanned["pending"], [])

    def test_image_without_text_goes_pending(self):
        self.write("shixiaobao.jpg", "fake-image")
        scanned = self.scan()
        self.assertEqual(scanned["entries"], [])
        self.assertEqual(len(scanned["pending"]), 1)
        self.assertIn("待识别", scanned["pending"][0]["reason"])

    def test_text_without_image_keeps_but_marks(self):
        self.write("enyuan.txt", PASS_TEXT)
        scanned = self.scan()
        self.assertEqual(len(scanned["entries"]), 1)
        self.assertNotIn("evidence", scanned["entries"][0])
        self.assertIn("无图证", scanned["entries"][0]["scan_note"])

    def test_duplicate_images_are_problem_not_guessed(self):
        self.write("dup.jpg", "a")
        self.write("dup.png", "b")
        self.write("dup.txt", PASS_TEXT)
        scanned = self.scan()
        self.assertEqual(scanned["entries"], [])
        self.assertEqual(len(scanned["problems"]), 1)
        self.assertIn("同名背标照片冲突", scanned["problems"][0]["reason"])

    def test_sidecar_json_carries_name_price_spec(self):
        import json as _json

        self.write("fugu.jpg", "fake-image")
        self.write("fugu.txt", PASS_TEXT)
        self.write("fugu.json", _json.dumps({"name": "赴谷 有机纯荞麦扁面", "price": 12.9, "spec": "200g"}))
        scanned = self.scan()
        entry = scanned["entries"][0]
        self.assertEqual(entry["name"], "赴谷 有机纯荞麦扁面")
        self.assertEqual(entry["price"], 12.9)

    def test_broken_sidecar_is_problem(self):
        self.write("bad.jpg", "fake-image")
        self.write("bad.txt", PASS_TEXT)
        self.write("bad.json", "{not json")
        scanned = self.scan()
        self.assertEqual(scanned["entries"], [])
        self.assertEqual(len(scanned["problems"]), 1)

    def test_run_scan_builds_three_way_table(self):
        from src.ocr_batch import run_scan

        self.write("jinshahe.jpg", "img1")
        self.write("jinshahe.txt", PASS_TEXT)
        self.write("jinshahe.json", '{"name":"金沙河 100%荞麦刀削面","price":16.9,"spec":"1000g"}')
        self.write("baixiang.jpg", "img2")
        self.write("baixiang.txt", FAIL_TEXT)
        self.write("peng.jpg", "img3")
        result = run_scan(self.root, state={"skus": {}, "platform_days": {}})
        self.assertEqual(len(result["groups"]["A"]), 1)
        self.assertEqual(result["groups"]["A"][0]["name"], "金沙河 100%荞麦刀削面")
        self.assertAlmostEqual(result["groups"]["A"][0]["price_per_500g"], 8.45, places=2)
        self.assertEqual(len(result["groups"]["不合格"]), 1)
        self.assertEqual(len(result["pending"]), 1)
        md = render_markdown(result, "medical-medium", "level_3")
        self.assertIn("## 待识别", md)

    def test_run_scan_ignores_unrelated_files(self):
        from src.ocr_batch import run_scan

        self.write("notes.pdf", "x")
        self.write("readme.md", "x")
        result = run_scan(self.root, state={"skus": {}, "platform_days": {}})
        self.assertEqual(result["count"], 0)

    def test_missing_directory_raises(self):
        from src.ocr_batch import scan_dir

        with self.assertRaises(ValueError):
            scan_dir(self.root / "nope")


class ChecklistTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content):
        (self.root / name).write_text(content, encoding="utf-8")

    def test_meta_only_sku_is_marked_as_to_collect(self):
        from src.ocr_batch import scan_dir

        self.write("kejinou-1l.json", '{"name":"柯金偶 枫叶树糖浆","price":131,"spec":"1L"}')
        item = scan_dir(self.root)["pending"][0]
        self.assertIn("待采集", item["reason"])
        self.assertEqual(item["meta"]["name"], "柯金偶 枫叶树糖浆")

    def test_checklist_written_per_sku(self):
        from src.ocr_batch import write_checklists

        self.write(
            "kejinou-1l.json",
            '{"name":"柯金偶 枫叶树糖浆","price":131,"spec":"1L","store":"永惠康食品店"}',
        )
        self.write("kirkland-1l.json", '{"name":"柯克兰 有机枫糖浆","price":198,"spec":"1L"}')
        paths = write_checklists(self.root, today="2026-12-03")
        self.assertEqual(len(paths), 2)
        text = (self.root / "kejinou-1l.md").read_text(encoding="utf-8")
        self.assertIn("背标待核清单", text)
        self.assertIn("永惠康食品店", text)
        self.assertIn("待采集", text)
        self.assertIn("kejinou-1l.jpg", text)
        self.assertIn("是否含小麦", text)

    def test_complete_sku_gets_no_checklist(self):
        from src.ocr_batch import write_checklists

        self.write("ok.jpg", "img")
        self.write("ok.txt", PASS_TEXT)
        self.assertEqual(write_checklists(self.root), [])

    def test_text_only_sku_gets_checklist_for_photo(self):
        from src.ocr_batch import write_checklists

        self.write("onlytext.txt", PASS_TEXT)
        paths = write_checklists(self.root)
        self.assertEqual(len(paths), 1)
        self.assertIn("无图证", (self.root / "onlytext.md").read_text(encoding="utf-8"))

    def test_checklist_into_custom_dir(self):
        from src.ocr_batch import write_checklists

        self.write("a.json", '{"name":"A"}')
        out = self.root / "_todo"
        paths = write_checklists(self.root, out)
        self.assertEqual(len(paths), 1)
        self.assertTrue(paths[0].endswith("_todo/a.md"))


if __name__ == "__main__":
    unittest.main()
