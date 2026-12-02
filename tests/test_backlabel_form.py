"""背标投稿入库（公开收集表）测试：来源绑定降级 + 字段映射。"""

import unittest

from src.backlabel_form import binding_of, build_row, make_sku, run
from src.ocr import BINDING_NONE, BINDING_ORDER, quality, verify

SOY = "配料：荞麦粉、饮用水\n净含量：1kg"
MAPLE = "配料：枫树糖浆\n净含量：1L"
EMPTY_STATE = {"skus": {}, "platform_days": {}}


class SingleIngredientGateTests(unittest.TestCase):
    def test_maple_label_passes_gate(self) -> None:
        # 单一配料的背标天然短，不能被当成截断
        self.assertTrue(quality("枫树糖浆")["ok"])

    def test_two_char_block_still_blocked(self) -> None:
        self.assertFalse(quality("荞麦")["ok"])


class BindingTests(unittest.TestCase):
    def test_order_id_means_bound(self) -> None:
        self.assertEqual(binding_of({"order_id": "7012345678"}), BINDING_ORDER)

    def test_short_or_missing_proof_is_unbound(self) -> None:
        self.assertEqual(binding_of({"order_id": ""}), BINDING_NONE)
        self.assertEqual(binding_of({"order_id": "12"}), BINDING_NONE)

    def test_official_photo_can_reach_a(self) -> None:
        result = verify("s1", MAPLE, state=EMPTY_STATE)
        self.assertEqual(result["level"], "A")

    def test_order_bound_capped_at_a_minus(self) -> None:
        result = verify("s2", MAPLE, state=EMPTY_STATE, binding=BINDING_ORDER)
        self.assertEqual(result["level"], "A-")

    def test_unbound_capped_at_b(self) -> None:
        result = verify("s3", MAPLE, state=EMPTY_STATE, binding=BINDING_NONE)
        self.assertEqual(result["level"], "B")

    def test_unbound_fail_stays_fail(self) -> None:
        result = verify("s4", "配料：小麦粉、糖\n净含量：1kg", state=EMPTY_STATE, binding=BINDING_NONE)
        self.assertEqual(result["level"], "不合格")


class FieldMappingTests(unittest.TestCase):
    def test_build_row_maps_base_fields(self) -> None:
        row = build_row(
            {
                "name": "柯金偶 枫叶糖浆",
                "sku": "kejinou-1l",
                "platform": "抖音",
                "store": "永惠康食品店",
                "spec": "1L",
                "price": 131,
                "order_id": "7012345678901234",
                "ocr_text": MAPLE,
            }
        )
        self.assertEqual(row["level"], "A-")
        self.assertEqual(row["fields"]["判定"], ["通过A-"])
        self.assertEqual(row["fields"]["识别文字（配料）"], "枫树糖浆")
        self.assertEqual(row["fields"]["平台"], ["抖音"])
        self.assertEqual(row["fields"]["价格"], 131)

    def test_unknown_platform_is_dropped(self) -> None:
        row = build_row({"name": "x", "platform": "微信小程序", "ocr_text": SOY})
        self.assertEqual(row["fields"]["平台"], [])

    def test_chinese_name_gets_placeholder_sku(self) -> None:
        sku = make_sku("某某枫糖浆", "500ml")
        self.assertTrue(sku.startswith("p-"))
        self.assertIn("500ml", sku)
        self.assertNotEqual(sku, "500ml")

    def test_run_counts_levels(self) -> None:
        result = run(
            [
                {"name": "a", "sku": "a-1", "order_id": "1234", "ocr_text": MAPLE},
                {"name": "b", "sku": "b-1", "ocr_text": "配料：小麦粉\n净含量：1kg"},
            ]
        )
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["by_level"], {"A-": 1, "不合格": 1})


if __name__ == "__main__":
    unittest.main()
