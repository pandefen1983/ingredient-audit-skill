"""OCR 回灌：把客服发来的背标照片文字送回引擎，并给出可采信等级。

分工：
- OCR 由 Agent 的图片识别能力完成（或人工逐字抄录）；
- 本模块只做三件事：清洗文本、抽出配料段、质量闸门 + 回灌判定。

硬规则：OCR 文本必须过质量闸门且引擎判 PASS，才允许升到 A 级；
乱码、缺“配料”标记、只截到半行，一律降为 B+ 并标人工复核。
"""

from __future__ import annotations

import argparse
import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

from .escalate import load_state, save_state
from .reporter import build_report

MARKER = re.compile(r"(配料表|配料|成份表|成分表|成份|成分)")
END_MARKER = re.compile(
    r"(净含量|净重|规格|保质期|储存|贮存|保存方法|生产日期|执行标准|营养成分表|"
    r"产品类型|食用方法|致敏|过敏原|生产商|委托方|产地|SC\d)"
)
# 允许出现在配料文本里的字符
ALLOWED = re.compile(r"[\u4e00-\u9fffA-Za-z0-9、，,。．.／/()（）%\+\-—:：\s*'’\"“”]")


def normalize(text: str) -> str:
    """全角转半角、去零宽字符、去字符间空格，保留分隔符。"""
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"[\u200b-\u200f\ufeff]", "", text)
    text = text.replace("丶", "、").replace("。", "。")
    # OCR 常见断字：荞 麦 粉 -> 荞麦粉；去除分隔符两侧多余空格
    text = re.sub(r"\s*([、，,。．()（）])\s*", r"\1", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def extract_ingredients(text: str) -> str:
    """从整页 OCR 文本里截出配料段；截不到返回空串。"""
    flat = normalize(text).replace("\n", " ")
    match = MARKER.search(flat)
    if not match:
        return ""
    tail = flat[match.end():]
    end = END_MARKER.search(tail)
    block = tail[: end.start()] if end else tail[:120]
    block = block.lstrip("：: ")
    return block.strip(" ，,。")


def junk_ratio(text: str) -> float:
    if not text:
        return 1.0
    bad = len(ALLOWED.sub("", text))
    return bad / len(text)


def quality(block: str) -> dict[str, Any]:
    """配料段质量闸门：长度、乱码比例、分隔符数量。"""
    reasons: list[str] = []
    if not block:
        return {"ok": False, "reasons": ["未找到“配料”标记"]}
    if len(block) < 3:
        reasons.append("配料段过短")
    if len(block) > 240:
        reasons.append("配料段过长，可能混入其他标签区域")
    ratio = junk_ratio(block)
    if ratio > 0.15:
        reasons.append(f"乱码比例 {ratio:.0%}")
    # 单一配料的背标本就短（如「枫树糖浆」），阈值放到 4 字；
    # 短于 4 字仍按截断处理（如只拍到「荞麦」），不许升 A。
    if not re.search(r"[、，,]", block) and len(block) < 4:
        reasons.append("缺少分隔符且内容过短")
    return {"ok": not reasons, "reasons": reasons, "length": len(block), "junk_ratio": round(ratio, 3)}


# 照片来源绑定：决定同样清晰的背标能给到哪一级
BINDING_OFFICIAL = "official"   # 官方/客服/生产商背标
BINDING_ORDER = "order"         # 自购自拍，且有订单号或购买凭证绑定
BINDING_NONE = "none"           # 公开投稿，无订单绑定

LEVEL_RANK = {"不合格": 0, "B": 1, "B+": 2, "A-": 3, "A": 4}


def cap_level(level: str, cap: str) -> str:
    """把等级压到不超过 cap；不合格永远不合格。"""
    if level == "不合格":
        return level
    return level if LEVEL_RANK[level] <= LEVEL_RANK[cap] else cap


def verify(
    sku: str,
    ocr_text: str,
    preset: str = "medical-medium",
    mode: str | None = "level_3",
    options: list[str] | None = None,
    evidence_path: str = "",
    sku_name: str = "",
    state: dict[str, Any] | None = None,
    now: float | None = None,
    binding: str = BINDING_OFFICIAL,
) -> dict[str, Any]:
    """回灌一张背标照片的 OCR 文本，算出等级并写入状态。

    binding 决定来源上限：official 可到 A；order 最高 A-；none 最高 B。
    公开收集表的陌生上传一律按 none 处理，除非补上了订单号。
    """
    block = extract_ingredients(ocr_text)
    quality_result = quality(block)

    report = build_report(block or ocr_text, preset, mode, options)
    verdict = report["conclusion"]

    if verdict == "FAIL":
        level = "不合格"
        notes = ["引擎判定含硬性排除项，直接剔除"]
        outcome = "photo"
    elif quality_result["ok"] and verdict == "PASS":
        level = "A"
        notes = ["背标 OCR + 引擎 PASS"]
        outcome = "photo"
        if binding == BINDING_ORDER:
            notes.append("自购自拍 + 订单绑定，最高 A-，不替代官方背标")
        elif binding == BINDING_NONE:
            notes.append("公开投稿，无订单绑定，最高 B")
    else:
        level = "B+"
        notes = (
            ["需人工复核：" + "、".join(quality_result["reasons"])]
            if quality_result["reasons"]
            else [f"引擎判 {verdict}，未达 A"]
        )
        outcome = "written_label"

    if level == "A" and binding == BINDING_ORDER:
        level = "A-"
    elif binding == BINDING_NONE:
        level = cap_level(level, "B")

    state = state if state is not None else load_state()
    now = now if now is not None else time.time()
    row = state.setdefault("skus", {}).setdefault(sku, {})
    if sku_name:
        row["name"] = sku_name
    row.update(
        {
            "outcome": outcome,
            "level": level,
            "answered_at": now,
            "requires_ocr_recheck": False,
            "binding": binding,
            "ocr": {
                "ingredients": block,
                "verdict": verdict,
                "quality": quality_result,
                "preset": report["preset"],
                "mode": report["mode"],
            },
            "notes": notes,
        }
    )
    if evidence_path:
        row["evidence_path"] = evidence_path
    save_state(state)
    return {
        "sku": sku,
        "level": level,
        "binding": binding,
        "verdict": verdict,
        "ingredients": block,
        "quality": quality_result,
        "notes": notes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="src.ocr", description="背标 OCR 文本清洗与回灌判定")
    sub = parser.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("verify", help="回灌 OCR 文本并写状态")
    v.add_argument("--sku", required=True)
    v.add_argument("--text", default="")
    v.add_argument("--text-file", default="")
    v.add_argument("--preset", default="medical-medium")
    v.add_argument("--mode", default="level_3")
    v.add_argument("--option", action="append", default=[])
    v.add_argument("--evidence", default="")
    v.add_argument("--name", default="")

    c = sub.add_parser("clean", help="只看清洗与抽取结果，不判定")
    c.add_argument("--text", default="")
    c.add_argument("--text-file", default="")

    args = parser.parse_args(argv)
    text = args.text
    if getattr(args, "text_file", ""):
        text = Path(args.text_file).read_text(encoding="utf-8")

    if args.cmd == "clean":
        block = extract_ingredients(text)
        print(json.dumps({"ingredients": block, "quality": quality(block)}, ensure_ascii=False, indent=2))
        return 0

    result = verify(
        args.sku,
        text,
        preset=args.preset,
        mode=args.mode,
        options=args.option,
        evidence_path=args.evidence,
        sku_name=args.name,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
