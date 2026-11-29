from __future__ import annotations

import unittest

from src.ocr import extract_ingredients, junk_ratio, normalize, quality, verify

OCR_JIN = (
    "金 沙 河 100% 荞 麦 刀 削 面\n"
    "配料表：荞麦粉、饮用水\n"
    "净含量：1000克  保质期：12个月\n"
)


class NormalizeTests(unittest.TestCase):
    def test_removes_spaces_between_cjk_and_keeps_separators(self) -> None:
        self.assertEqual(normalize("荞 麦 粉 、饮 用 水"), "荞麦粉、饮用水")

    def test_fullwidth_to_halfwidth(self) -> None:
        self.assertIn("1000g", normalize("净含量：１０００ｇ"))


class ExtractTests(unittest.TestCase):
    def test_stops_at_net_weight(self) -> None:
        block = extract_ingredients(OCR_JIN)
        self.assertEqual(block, "荞麦粉、饮用水")

    def test_missing_marker_returns_empty(self) -> None:
        self.assertEqual(extract_ingredients("荞麦粉、饮用水"), "")

    def test_ingredient_list_with_parentheses(self) -> None:
        block = extract_ingredients("配料：荞麦粉、黑全麦粉（小麦）、饮用水 保质期12个月")
        self.assertIn("黑全麦粉", block)
        self.assertNotIn("保质期", block)


class QualityTests(unittest.TestCase):
    def test_garbage_text_fails_gate(self) -> None:
        gated = quality("������ ###")
        self.assertFalse(gated["ok"])

    def test_short_clean_block_passes(self) -> None:
        self.assertTrue(quality("荞麦粉、饮用水")["ok"])

    def test_junk_ratio_of_pure_chinese_is_zero(self) -> None:
        self.assertEqual(junk_ratio("荞麦粉、饮用水"), 0.0)


class VerifyTests(unittest.TestCase):
    def test_pass_becomes_a(self) -> None:
        result = verify("1001", OCR_JIN, state={"skus": {}, "platform_days": {}})
        self.assertEqual(result["level"], "A")
        self.assertEqual(result["verdict"], "PASS")

    def test_wheat_becomes_disqualified(self) -> None:
        result = verify(
            "1002",
            "配料表：小麦粉、荞麦粉、饮用水\n净含量：1kg",
            state={"skus": {}, "platform_days": {}},
        )
        self.assertEqual(result["level"], "不合格")
        self.assertEqual(result["verdict"], "FAIL")

    def test_whole_wheat_now_caught(self) -> None:
        result = verify(
            "1003",
            "配料表：荞麦粉、黑全麦粉、饮用水\n净含量：1kg",
            state={"skus": {}, "platform_days": {}},
        )
        self.assertEqual(result["verdict"], "FAIL")

    def test_garbage_never_reaches_a(self) -> None:
        result = verify("1004", "配料表：���、���\n", state={"skus": {}, "platform_days": {}})
        self.assertEqual(result["level"], "B+")
        self.assertIn("需人工复核", result["notes"][0])

    def test_state_is_persisted_without_recheck_flag(self) -> None:
        state = {"skus": {}, "platform_days": {}}
        verify("1005", OCR_JIN, state=state, evidence_path="evidence/1005.jpg")
        row = state["skus"]["1005"]
        self.assertEqual(row["level"], "A")
        self.assertFalse(row["requires_ocr_recheck"])
        self.assertEqual(row["evidence_path"], "evidence/1005.jpg")
        self.assertEqual(row["ocr"]["ingredients"], "荞麦粉、饮用水")

    def test_salt_warn_is_not_a(self) -> None:
        result = verify(
            "1006",
            "配料表：荞麦粉、饮用水、食盐\n净含量：1kg",
            mode="level_1",
            state={"skus": {}, "platform_days": {}},
        )
        self.assertEqual(result["verdict"], "WARN")
        self.assertNotEqual(result["level"], "A")


if __name__ == "__main__":
    unittest.main()
