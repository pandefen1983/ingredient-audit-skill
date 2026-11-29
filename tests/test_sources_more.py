from __future__ import annotations

import unittest

from src.pipeline import audit_sku, run_pipeline
from src.recall.planner import build_plan
from src.sources import (
    ADAPTERS,
    ali1688_to_sku,
    amazon_to_sku,
    brand_site_to_sku,
    iherb_to_sku,
    kuaituantuan_to_sku,
    pdd_to_sku,
    xhs_to_sku,
)
from src.sources.base import EvidenceType


class PddTests(unittest.TestCase):
    RAW = {"goods_id": "123456", "goods_name": "纯荞麦面条 500g", "min_price": "12.90", "spec": "500g"}

    def test_title_only_payload_is_grade_d(self) -> None:
        sku = pdd_to_sku(self.RAW)
        self.assertEqual(sku.platform, "pdd")
        self.assertEqual(sku.evidence_type, EvidenceType.D)
        self.assertIsNone(sku.ingredient_text)
        self.assertEqual(sku.price, 12.9)
        self.assertIn("goods_id=123456", sku.url)

    def test_undeclared_ingredient_text_is_only_a_claim(self) -> None:
        sku = pdd_to_sku({**self.RAW, "配料表": "荞麦粉、生活饮用水"})
        self.assertEqual(sku.evidence_type, EvidenceType.C)
        result = audit_sku(sku, "medical-medium", "level_3")
        self.assertEqual(result["conclusion"], "UNVERIFIED")

    def test_declared_detail_page_evidence_can_pass(self) -> None:
        sku = pdd_to_sku({**self.RAW, "配料表": "荞麦粉、生活饮用水", "evidence_type": "A"})
        self.assertEqual(sku.evidence_type, EvidenceType.A)
        result = audit_sku(sku, "medical-medium", "level_3")
        self.assertEqual(result["conclusion"], "PASS")

    def test_placeholder_ingredient_stays_unverified(self) -> None:
        sku = pdd_to_sku({**self.RAW, "配料表": "详见详情"})
        self.assertEqual(sku.evidence_type, EvidenceType.D)


class Ali1688Tests(unittest.TestCase):
    def test_wholesale_payload_maps_offer_url(self) -> None:
        sku = ali1688_to_sku(
            {"offer_id": "6789", "subject": "荞麦挂面批发", "price": "8.5", "unit": "500g"}
        )
        self.assertEqual(sku.platform, "1688")
        self.assertEqual(sku.url, "https://detail.1688.com/offer/6789.html")
        self.assertEqual(sku.evidence_type, EvidenceType.D)
        self.assertEqual(sku.price, 8.5)


class XhsTests(unittest.TestCase):
    def test_note_payload_is_unverified(self) -> None:
        sku = xhs_to_sku({"goods_id": "abc123", "title": "无麸质荞麦面条", "price": 19.9})
        self.assertEqual(sku.platform, "xhs")
        self.assertIn("goods-detail/abc123", sku.url)
        self.assertEqual(sku.evidence_type, EvidenceType.D)


class AmazonTests(unittest.TestCase):
    def test_marketplace_selects_domain_and_local_price(self) -> None:
        sku = amazon_to_sku(
            {"asin": "B00TEST", "marketplace": "de", "title": "Buckwheat noodles", "price": "€12.99"}
        )
        self.assertEqual(sku.url, "https://www.amazon.de/dp/B00TEST")
        self.assertEqual(sku.price, 12.99)

    def test_default_marketplace_is_com(self) -> None:
        sku = amazon_to_sku({"asin": "B00TEST", "title": "x"})
        self.assertEqual(sku.url, "https://www.amazon.com/dp/B00TEST")

    def test_detail_page_ingredients_are_grade_a(self) -> None:
        sku = amazon_to_sku(
            {"asin": "B00TEST", "title": "x", "ingredients": "buckwheat flour, water"}
        )
        self.assertEqual(sku.evidence_type, EvidenceType.A)


class IherbTests(unittest.TestCase):
    def test_ingredients_from_product_page_are_grade_a(self) -> None:
        sku = iherb_to_sku(
            {"product_id": "98765", "title": "Buckwheat pasta", "ingredients": "buckwheat flour"}
        )
        self.assertEqual(sku.url, "https://www.iherb.com/pr/98765")
        self.assertEqual(sku.evidence_type, EvidenceType.A)


class KuaituantuanTests(unittest.TestCase):
    def test_no_stable_url_and_no_evidence(self) -> None:
        sku = kuaituantuan_to_sku({"title": "手工荞麦面 5袋", "price": 39.9})
        self.assertEqual(sku.platform, "kuaituantuan")
        self.assertEqual(sku.url, "")
        self.assertEqual(sku.evidence_type, EvidenceType.D)
        self.assertIn("快团团", sku.evidence_note)

    def test_share_link_is_preserved(self) -> None:
        sku = kuaituantuan_to_sku({"title": "x", "share_url": "https://k.kuaituantuan.com/x"})
        self.assertEqual(sku.url, "https://k.kuaituantuan.com/x")


class BrandSiteTests(unittest.TestCase):
    def test_official_page_ingredients_can_fail_on_exclusion(self) -> None:
        sku = brand_site_to_sku(
            {
                "brand": "Acme",
                "url": "https://acme.example.com/p/1",
                "title": "Buckwheat noodle",
                "配料表": "荞麦粉、小麦粉、生活饮用水",
            }
        )
        self.assertEqual(sku.evidence_type, EvidenceType.A)
        self.assertIn("Acme", sku.evidence_note)
        result = audit_sku(sku, "medical-medium", "level_3")
        self.assertEqual(result["conclusion"], "FAIL")

    def test_wrapper_without_url_has_empty_url(self) -> None:
        sku = brand_site_to_sku({"title": "x"})
        self.assertEqual(sku.url, "")


class RegistryAndPlanTests(unittest.TestCase):
    def test_registry_has_every_platform(self) -> None:
        expected = {
            "douyin",
            "jd",
            "taobao",
            "pdd",
            "1688",
            "xhs",
            "amazon",
            "iherb",
            "kuaituantuan",
            "brand_site",
        }
        self.assertEqual(set(ADAPTERS), expected)

    def test_pipeline_mixes_new_platforms_with_evidence_gate(self) -> None:
        skus = [
            pdd_to_sku({"goods_id": "1", "goods_name": "荞麦面", "配料表": "荞麦粉、水"}),
            brand_site_to_sku({"url": "https://a.b/1", "title": "荞麦面", "配料表": "荞麦粉、水"}),
            xhs_to_sku({"goods_id": "9", "title": "荞麦面"}),
        ]
        output = run_pipeline(skus, "medical-medium", "level_3")
        funnel = output["funnel"]
        self.assertEqual(funnel["recalled"], 3)
        self.assertEqual(funnel["with_trusted_evidence"], 1)
        self.assertEqual(funnel["verdicts"]["UNVERIFIED"], 2)

    def test_plan_supports_platform_without_category_tree(self) -> None:
        plan = build_plan("面条", platforms=["pdd", "brand_site"])
        self.assertTrue(plan.queries)
        self.assertEqual({q.platform for q in plan.queries}, {"pdd", "brand_site"})
        self.assertEqual(plan.categories, [])


if __name__ == "__main__":
    unittest.main()
