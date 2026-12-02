"""公开背标收集表 → 商品信息入库（识别文字 + 判定）。

用途：把用户在公开飞书表单里提交的「背标照片 + 订单号 + 商品信息」转成两样东西：

1. 本地证据记录（`evidence/<sku>.json` 形态），供 `src.ocr_batch` 扫目录、算元/斤、出待核清单；
2. 飞书多维表「商品背标」可直接写回的字段映射（`识别文字（配料）`、`判定`），
   用 `lark-cli base +record-batch-update` 回填。

分工边界（与 SKILL.md 一致）：
- OCR 不在这里做。文字由 Agent 的图片识别能力逐字读出，或人工抄录，作为 `ocr_text` 传入；
- 本模块只做清洗、回灌判定、来源绑定降级、字段映射。

来源绑定（决定同样清晰的背标能给到哪一级）：
- 自购自拍且填了订单号/购买凭证 → `order` → 最高 A-；
- 公开投稿、没有订单绑定 → `none` → 最高 B，只能当线索，不得进合格结果；
- 官方/客服/生产商背标走 `src.ocr verify`（默认 official，最高 A）。

用法：
    python -m src.backlabel_form --input submissions.json --out .cache/intake.json
    python -m src.backlabel_form --input submissions.json --writeback .cache/writeback.json
"""

from __future__ import annotations

import argparse
import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

from .ocr import BINDING_NONE, BINDING_ORDER, verify

# 引擎等级 -> 飞书「判定」单选值
VERDICT_OPTION: dict[str, str] = {
    "A": "通过A",
    "A-": "通过A-",
    "B+": "待复核B+",
    "B": "线索B",
    "不合格": "不合格",
}

PLATFORMS = ("抖音", "京东", "淘宝", "天猫", "拼多多", "快团团", "其他")

FORM_FIELDS = (
    "商品名",
    "SKU",
    "平台",
    "店铺",
    "规格",
    "价格",
    "订单号或购买凭证",
    "背标照片",
    "识别文字（配料）",
    "判定",
    "备注",
)


def binding_of(submission: dict[str, Any]) -> str:
    """有订单号/凭证就绑定，否则按陌生投稿降级。订单号要能对上具体商品才算。"""
    proof = str(submission.get("order_id") or submission.get("订单号或购买凭证") or "").strip()
    return BINDING_ORDER if len(proof) >= 4 else BINDING_NONE


def make_sku(name: str, spec: str = "") -> str:
    """品牌+规格的小写连字符 SKU，中文品牌无法转写时用 `p-` 前缀占位。"""
    name_ascii = re.sub(r"[^a-zA-Z]+", "", unicodedata.normalize("NFKD", name)).lower()
    spec_ascii = re.sub(r"[^a-zA-Z0-9]+", "-", unicodedata.normalize("NFKD", spec)).strip("-").lower()
    if not name_ascii:
        # 纯中文品牌没有可转写前缀，用哈希占位，避免只拿规格当 SKU
        return "p-" + str(abs(hash(name)) % 100000) + (("-" + spec_ascii) if spec_ascii else "")
    return re.sub(r"-{2,}", "-", (name_ascii + ("-" + spec_ascii if spec_ascii else "")).strip("-"))


def build_row(submission: dict[str, Any], state: dict[str, Any] | None = None) -> dict[str, Any]:
    """处理一条投稿：回灌 OCR → 判等级 → 生成入库字段。"""
    name = str(submission.get("name") or submission.get("商品名") or "").strip()
    spec = str(submission.get("spec") or submission.get("规格") or "").strip()
    sku = str(submission.get("sku") or submission.get("SKU") or "").strip() or make_sku(name, spec)
    ocr_text = str(submission.get("ocr_text") or submission.get("识别文字（配料）") or "")
    binding = binding_of(submission)

    result = verify(
        sku,
        ocr_text,
        sku_name=name,
        binding=binding,
        state=state if state is not None else {"skus": {}, "platform_days": {}},
    )
    level = result["level"]
    option = VERDICT_OPTION.get(level, "待采集")

    note_parts = [str(submission.get("note") or submission.get("备注") or "").strip()]
    if binding == BINDING_NONE:
        note_parts.append("公开投稿，无订单绑定，最高 B；要进合格结果需补订单或官方背标")
    note_parts = [n for n in note_parts if n]

    return {
        "sku": sku,
        "name": name,
        "binding": binding,
        "level": level,
        "verdict": result["verdict"],
        "ingredients": result["ingredients"],
        "quality_ok": result["quality"]["ok"],
        "notes": result["notes"],
        "fields": {
            "商品名": name,
            "SKU": sku,
            "平台": [p for p in [str(submission.get("platform") or submission.get("平台") or "").strip()] if p in PLATFORMS],
            "店铺": str(submission.get("store") or submission.get("店铺") or "").strip(),
            "规格": spec,
            "价格": submission.get("price") or submission.get("价格"),
            "识别文字（配料）": result["ingredients"] or ocr_text.strip(),
            "判定": [option],
            "备注": "；".join(note_parts),
        },
    }


def run(submissions: list[dict[str, Any]]) -> dict[str, Any]:
    state: dict[str, Any] = {"skus": {}, "platform_days": {}}
    rows = [build_row(s, state) for s in submissions]
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["level"]] = counts.get(row["level"], 0) + 1
    return {"rows": rows, "count": len(rows), "by_level": counts, "checked_at": time.time()}


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# 背标投稿入库结果",
        "",
        f"共 {result['count']} 条：" + "，".join(f"{k} {v}" for k, v in result["by_level"].items()),
        "",
        "| SKU | 商品名 | 绑定 | 等级 | 引擎 | 判定 |",
        "|---|---|---|---|---|---|",
    ]
    for row in result["rows"]:
        lines.append(
            f"| `{row['sku']}` | {row['name']} | {row['binding']} | {row['level']} | "
            f"{row['verdict']} | {row['fields']['判定'][0]} |"
        )
    lines += [
        "",
        "证据阶梯：官方/客服背标 + OCR 过闸 + 引擎 PASS = A；自购自拍且有订单号 = A-；"
        "公开投稿无订单 = B（线索，不进合格结果）；引擎非 PASS = B+/不合格。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="公开背标投稿 → 商品信息入库")
    parser.add_argument("--input", required=True, help='submissions.json：{"submissions":[...]} 或数组')
    parser.add_argument("--out", default="", help="本地证据记录输出 JSON")
    parser.add_argument("--writeback", default="", help="飞书多维表回填 JSON（记录字段映射）")
    parser.add_argument("--md", default="", help="Markdown 结果表输出")
    args = parser.parse_args(argv)

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    submissions = data.get("submissions") if isinstance(data, dict) else data
    result = run(submissions or [])

    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.writeback:
        Path(args.writeback).parent.mkdir(parents=True, exist_ok=True)
        patch = {"records": [{"sku": r["sku"], "fields": r["fields"]} for r in result["rows"]]}
        Path(args.writeback).write_text(json.dumps(patch, ensure_ascii=False, indent=2), encoding="utf-8")
    print(render_markdown(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
