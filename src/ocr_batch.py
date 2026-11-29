"""批量取证结果表：一次会话里拿到的多张背标，跑成 A / B+ / 不合格 三栏。

单独成模块是为了不把 CLI 和表格渲染塞进 src/ocr.py 的核心判定里；
判定逻辑仍然只有一处（src.ocr.verify），这里只做循环与汇总。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .ocr import verify
from .pricer import normalize_price

GROUPS = ("A", "B+", "不合格")


def _read_text(entry: dict[str, Any]) -> str:
    if entry.get("text"):
        return str(entry["text"])
    path = entry.get("text_file")
    if path:
        return Path(path).read_text(encoding="utf-8")
    return ""


def run_batch(
    entries: list[dict[str, Any]],
    preset: str = "medical-medium",
    mode: str | None = "level_3",
    options: list[str] | None = None,
    state: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for entry in entries:
        sku = str(entry.get("sku") or entry.get("name") or "").strip()
        if not sku:
            continue
        result = verify(
            sku,
            _read_text(entry),
            preset=preset,
            mode=mode,
            options=options,
            evidence_path=str(entry.get("evidence") or ""),
            sku_name=str(entry.get("name") or ""),
            state=state,
            now=now,
        )
        unit_price = None
        pricing_error = ""
        if entry.get("price") is not None and entry.get("spec"):
            try:
                unit_price = normalize_price(entry["price"], entry["spec"]).get("price_per_500g")
            except (ValueError, KeyError, TypeError) as exc:
                pricing_error = str(exc)
        rows.append(
            {
                "sku": sku,
                "name": entry.get("name") or sku,
                "level": result["level"],
                "verdict": result["verdict"],
                "ingredients": result["ingredients"],
                "notes": result["notes"],
                "price_per_500g": unit_price,
                "pricing_error": pricing_error,
            }
        )

    by_level = {level: [r for r in rows if r["level"] == level] for level in GROUPS}
    by_level["A"] = sorted(
        by_level["A"],
        key=lambda r: (r["price_per_500g"] is None, r["price_per_500g"] or 0),
    )
    return {"rows": rows, "groups": by_level, "count": len(rows)}


def render_markdown(result: dict[str, Any], preset: str, mode: str | None) -> str:
    lines = [f"# 本轮背标取证结果（{preset} / {mode or '-'}）", ""]
    lines.append(
        f"共 {result['count']} 条：合格 A {len(result['groups']['A'])}，"
        f"待复核 B+ {len(result['groups']['B+'])}，不合格 {len(result['groups']['不合格'])}"
    )
    lines.append("")

    lines.append("## 合格（A：背标 OCR + 引擎 PASS）")
    lines.append("")
    if not result["groups"]["A"]:
        lines.append("本轮无。")
    else:
        lines.append("| 商品 | 配料 | 元/斤 | SKU |")
        lines.append("|---|---|---|---|")
        for row in result["groups"]["A"]:
            price = f"{row['price_per_500g']:.2f}" if row["price_per_500g"] else "待核"
            lines.append(f"| {row['name']} | {row['ingredients']} | {price} | `{row['sku']}` |")
    lines.append("")

    lines.append("## 待复核（B+：OCR 质量不过或引擎非 PASS，未计入合格）")
    lines.append("")
    if not result["groups"]["B+"]:
        lines.append("本轮无。")
    else:
        lines.append("| 商品 | 配料（OCR） | 原因 | SKU |")
        lines.append("|---|---|---|---|")
        for row in result["groups"]["B+"]:
            reason = "；".join(row["notes"])
            lines.append(f"| {row['name']} | {row['ingredients'] or '未截到'} | {reason} | `{row['sku']}` |")
    lines.append("")

    lines.append("## 不合格（含硬性排除项，直接剔除）")
    lines.append("")
    if not result["groups"]["不合格"]:
        lines.append("本轮无。")
    else:
        lines.append("| 商品 | 配料（OCR） | 结论 | SKU |")
        lines.append("|---|---|---|---|")
        for row in result["groups"]["不合格"]:
            lines.append(f"| {row['name']} | {row['ingredients']} | {row['verdict']} | `{row['sku']}` |")
    lines.append("")

    errors = [r for r in result["rows"] if r["pricing_error"]]
    if errors:
        lines.append("## 价格未能换算")
        lines.append("")
        for row in errors:
            lines.append(f"- {row['name']}：{row['pricing_error']}")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="src.ocr_batch", description="批量背标 OCR 结果表")
    parser.add_argument("--input", required=True, help="JSON 数组，或 {entries:[...]}")
    parser.add_argument("--preset", default="medical-medium")
    parser.add_argument("--mode", default="level_3")
    parser.add_argument("--option", action="append", default=[])
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
    entries = raw.get("entries", raw) if isinstance(raw, dict) else raw
    result = run_batch(entries, args.preset, args.mode, args.option)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.out:
        Path(args.out).write_text(
            render_markdown(result, args.preset, args.mode), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
