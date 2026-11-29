from __future__ import annotations

import time
import unittest

from src.escalate import (
    COOLDOWN_HOURS,
    MAX_PER_PLATFORM_PER_DAY,
    OUTCOME_LEVEL,
    build_follow_up,
    build_message,
    plan,
    record,
    render_markdown,
)


class EscalatePlanTests(unittest.TestCase):
    def cand(self, **kw):
        base = {
            "sku": "1001",
            "name": "某品牌 荞麦刀削面 1kg",
            "platform": "jd",
            "url": "https://item.jd.com/1001.html",
            "preset": "medical-medium",
            "status": "unverified",
            "ingredients": "",
        }
        base.update(kw)
        return base

    def test_verified_and_failed_candidates_are_not_asked(self):
        result = plan(
            [
                self.cand(sku="a", status="pass", ingredients="荞麦粉、饮用水"),
                self.cand(sku="b", status="fail", ingredients="小麦粉、水"),
            ],
            state={"skus": {}, "platform_days": {}},
        )
        self.assertEqual(result["requests"], [])
        reasons = " ".join(s["reason"] for s in result["skipped"])
        self.assertIn("pass", reasons)
        self.assertIn("fail", reasons)

    def test_missing_ingredients_ranks_above_missing_gluten(self):
        result = plan(
            [
                self.cand(sku="g", ingredients="荞麦粉、水", gluten_statement=""),
                self.cand(sku="i", ingredients=""),
            ],
            state={"skus": {}, "platform_days": {}},
        )
        self.assertEqual(result["requests"][0]["sku"], "i")
        self.assertIn("缺配料表原文", result["requests"][0]["needs_cn"])

    def test_message_contains_sku_name_and_both_asks(self):
        msg = build_message(self.cand(needs=["ingredients", "gluten"]))
        self.assertIn("某品牌 荞麦刀削面 1kg", msg)
        self.assertIn("配料表照片", msg)
        self.assertIn("小麦、大麦、黑麦或麸质", msg)

    def test_follow_up_pushes_for_exact_answer(self):
        text = build_follow_up(self.cand())
        self.assertIn("确切信息", text)

    def test_batch_cap(self):
        candidates = [self.cand(sku=f"s{i}") for i in range(9)]
        result = plan(candidates, max_requests=5, state={"skus": {}, "platform_days": {}})
        self.assertEqual(len(result["requests"]), 5)

    def test_cooldown_blocks_repeat_ask(self):
        now = 1_700_000_000.0
        state = {"skus": {"1001": {"last_asked": now - 3600}}, "platform_days": {}}
        result = plan([self.cand()], state=state, now=now)
        self.assertEqual(result["requests"], [])
        self.assertIn("冷却期", result["skipped"][0]["reason"])

    def test_cooldown_expires(self):
        now = 1_700_000_000.0
        state = {
            "skus": {"1001": {"last_asked": now - (COOLDOWN_HOURS + 1) * 3600}},
            "platform_days": {},
        }
        result = plan([self.cand()], state=state, now=now)
        self.assertEqual(len(result["requests"]), 1)

    def test_daily_platform_limit(self):
        now = 1_700_000_000.0
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        state = {
            "skus": {},
            "platform_days": {"jd": {"date": today, "count": MAX_PER_PLATFORM_PER_DAY}},
        }
        result = plan([self.cand()], state=state, now=now)
        self.assertEqual(result["requests"], [])
        self.assertIn("上限", result["skipped"][0]["reason"])

    def test_platform_counter_resets_next_day(self):
        now = 1_700_000_000.0
        state = {"skus": {}, "platform_days": {"jd": {"date": "2023-11-13", "count": 99}}}
        result = plan([self.cand()], state=state, now=now)
        self.assertEqual(len(result["requests"]), 1)

    def test_markdown_is_pasteable(self):
        result = plan([self.cand()], state={"skus": {}, "platform_days": {}})
        md = render_markdown(result)
        self.assertIn("客服取证任务单", md)
        self.assertIn("```text", md)


class EscalateRecordTests(unittest.TestCase):
    def test_oral_answer_never_reaches_a(self):
        row = record("1001", "oral_no_gluten", state={"skus": {}, "platform_days": {}})
        self.assertEqual(row["level"], "B")
        self.assertNotEqual(row["level"], "A")

    def test_vague_answer_stays_unverified(self):
        row = record("1002", "vague", state={"skus": {}, "platform_days": {}})
        self.assertEqual(row["level"], "待核实")

    def test_photo_requires_ocr_recheck(self):
        row = record(
            "1003",
            "photo",
            state={"skus": {}, "platform_days": {}},
            evidence_path="evidence/1003.jpg",
        )
        self.assertEqual(row["level"], "A")
        self.assertTrue(row["requires_ocr_recheck"])
        self.assertEqual(row["evidence_path"], "evidence/1003.jpg")

    def test_unknown_outcome_rejected(self):
        with self.assertRaises(ValueError):
            record("1004", "trust_me_bro", state={"skus": {}, "platform_days": {}})

    def test_outcome_ladder_is_ordered(self):
        self.assertEqual(OUTCOME_LEVEL["photo"], "A")
        self.assertEqual(OUTCOME_LEVEL["written_label"], "B+")
        self.assertEqual(OUTCOME_LEVEL["oral_no_gluten"], "B")


if __name__ == "__main__":
    unittest.main()
