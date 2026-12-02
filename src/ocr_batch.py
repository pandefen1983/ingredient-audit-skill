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

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".tif", ".tiff"}
TEXT_SUFFIXES = {".txt"}  # 只认 .txt，避免把 README.md 之类文档当背标文本
META_SUFFIXES = {".json"}


def _read_text(entry: dict[str, Any]) -> str:
    if entry.get("text"):
        return str(entry["text"])
    path = entry.get("text_file")
    if path:
        return Path(path).read_text(encoding="utf-8")
    return ""


def scan_dir(root: str | Path) -> dict[str, Any]:
    """扫目录：按同名不同后缀配对 <sku>.jpg + <sku>.txt，可选 <sku>.json 带名称/价格。

    配对规则：
    - 只有图没有文本 -> 进 pending（待识别），必须先 OCR 才能回灌；
    - 只有文本没有图 -> 仍回灌，但标“无图证”，最高只能到 B+；
    - 同名文件多于一个（两张图 / 两个 txt / 两个 json）-> 进 problems，绝不瞎配。
    """
    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"目录不存在：{base}")

    groups: dict[str, dict[str, list[Path]]] = {}
    for item in sorted(base.iterdir()):
        if not item.is_file():
            continue
        suffix = item.suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            slot = "image"
        elif suffix in TEXT_SUFFIXES:
            slot = "text"
        elif suffix in META_SUFFIXES:
            slot = "meta"
        else:
            continue
        groups.setdefault(item.stem, {"image": [], "text": [], "meta": []})[slot].append(item)

    entries: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []

    for stem, found in groups.items():
        for slot, label in (("text", "OCR 文本"), ("image", "背标照片"), ("meta", "同名 json")):
            if len(found[slot]) > 1:
                problems.append(
                    {
                        "sku": stem,
                        "reason": f"同名{label}冲突：" + "、".join(p.name for p in found[slot]),
                    }
                )
                break
        else:
            meta: dict[str, Any] = {}
            if found["meta"]:
                try:
                    meta = json.loads(found["meta"][0].read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    problems.append({"sku": stem, "reason": f"同名 json 不是合法 JSON：{exc}"})
                    continue
                if not isinstance(meta, dict):
                    problems.append({"sku": stem, "reason": "同名 json 顶层必须是对象"})
                    continue
            name = str(meta.get("name") or stem)

            if not found["text"]:
                if found["image"]:
                    reason = "待识别：只有背标照片、没有 OCR 文本，先对图片做 OCR 再回灌"
                else:
                    reason = "待采集：目录里没有背标照片也没有 OCR 文本，只有商品元数据"
                pending.append(
                    {
                        "sku": stem,
                        "name": name,
                        "image": str(found["image"][0]) if found["image"] else "",
                        "reason": reason,
                        "meta": meta,
                    }
                )
                continue

            entry: dict[str, Any] = {
                "sku": stem,
                "name": name,
                "text_file": str(found["text"][0]),
                "meta": meta,
            }
            if found["image"]:
                entry["evidence"] = str(found["image"][0])
            else:
                entry["scan_note"] = "无图证：只有 OCR 文本、没有背标照片，最高只能到 B+"
            for key in ("price", "spec"):
                if meta.get(key) is not None:
                    entry[key] = meta[key]
            entries.append(entry)

    return {
        "root": str(base),
        "entries": entries,
        "pending": pending,
        "problems": problems,
    }



CHECKLIST_QUESTIONS = (
    "背标配料表清晰照片（要含配料、食品添加剂、过敏原/共线提示、净含量）",
    "是否含小麦、大麦、黑麦或任何麸质来源（含酱油、麦芽糊精等隐藏来源）",
    "是否与含小麦/麸质产品共线生产",
)


def render_checklist(
    sku: str,
    name: str,
    reason: str,
    meta: dict[str, Any] | None = None,
    has_image: bool = False,
    preset: str = "medical-medium",
    mode: str | None = "level_3",
    today: str = "",
) -> str:
    meta = meta or {}
    lines = [f"# 背标待核清单：{name}", ""]
    lines.append(f"- SKU：`{sku}`")
    lines.append(f"- 当前状态：{reason}")
    lines.append(f"- 预设：{preset} / {mode or '-'}")
    if today:
        lines.append(f"- 生成日期：{today}")
    lines.append("")

    lines.append("## 商品信息（来自商品页，属 B 级证据，不能单独判合格）")
    lines.append("")
    if meta.get("store"):
        lines.append(f"- 店铺：{meta['store']}")
    if meta.get("spec"):
        lines.append(f"- 规格：{meta['spec']}")
    if meta.get("price") is not None:
        lines.append(f"- 价格：{meta['price']}")
    if meta.get("page_ingredients"):
        lines.append(f"- 页面配料原文：{meta['page_ingredients']}")
    if meta.get("url"):
        lines.append(f"- 商品链接：{meta['url']}")
    lines.append("")

    lines.append("## 要向客服索取的三样")
    lines.append("")
    for idx, question in enumerate(CHECKLIST_QUESTIONS, 1):
        lines.append(f"{idx}. {question}")
    lines.append("")
    lines.append("> 话术：麻烦发一张这款的背标配料表照片，并确认是否含小麦/麸质、是否与含小麦产品共线，谢谢。")
    lines.append("")

    lines.append("## 存盘命名（同名配对，扫目录靠文件名配对）")
    lines.append("")
    lines.append(f"- 背标照片：`{sku}.jpg`")
    lines.append(f"- OCR 文本：`{sku}.txt`（对照片逐字识别后写入，保留“配料表：…”开头）")
    lines.append(f"- 元数据：`{sku}.json`（已有则可直接编辑本清单里的字段）")
    if has_image:
        lines.append("- 当前已有照片，缺 `.txt`：先 OCR，再回灌。")
    lines.append("")

    lines.append("## 回灌命令")
    lines.append("")
    lines.append("在 evidence/ 的上一级目录执行（不在该目录执行时，把 --input-dir 换成 evidence 的绝对路径）：")
    lines.append("")
    lines.append("```bash")
    lines.append("python -m src.ocr_batch --input-dir evidence/ --out .cache/verify_table.md")
    lines.append("```")
    lines.append("")
    lines.append("证据阶梯：背标照片 + OCR 过质量闸门且引擎 PASS = A；客服逐字给配料文字 = B+；口头称无麸质 = B；含糊答复 = 待核实。")
    return "\n".join(lines)


def write_checklists(
    root: str | Path,
    out_dir: str | Path | None = None,
    preset: str = "medical-medium",
    mode: str | None = "level_3",
    today: str = "",
) -> list[str]:
    """为缺图或缺文本的 SKU 各写一份背标待核清单；已有完整图文的跳过。"""
    scanned = scan_dir(root)
    out = Path(out_dir) if out_dir else Path(root)
    out.mkdir(parents=True, exist_ok=True)

    items: list[tuple[str, str, str, dict[str, Any], bool]] = []
    for item in scanned["pending"]:
        items.append(
            (
                item["sku"],
                item["name"],
                item["reason"],
                item.get("meta") or {},
                bool(item.get("image")),
            )
        )
    for entry in scanned["entries"]:
        if entry.get("scan_note"):
            items.append(
                (entry["sku"], entry["name"], entry["scan_note"], entry.get("meta") or {}, False)
            )

    paths: list[str] = []
    for sku, name, reason, meta, has_image in items:
        path = out / f"{sku}.md"
        path.write_text(
            render_checklist(sku, name, reason, meta, has_image, preset, mode, today),
            encoding="utf-8",
        )
        paths.append(str(path))
    return paths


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
        notes = list(result["notes"])
        if entry.get("scan_note"):
            notes.append(str(entry["scan_note"]))
        rows.append(
            {
                "sku": sku,
                "name": entry.get("name") or sku,
                "level": result["level"],
                "verdict": result["verdict"],
                "ingredients": result["ingredients"],
                "notes": notes,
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


def run_scan(
    root: str | Path,
    preset: str = "medical-medium",
    mode: str | None = "level_3",
    options: list[str] | None = None,
    state: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """扫目录 + 批量判定：把 scan_dir 的配对结果直接跑成三栏表。"""
    scanned = scan_dir(root)
    result = run_batch(scanned["entries"], preset, mode, options, state=state, now=now)
    result["root"] = scanned["root"]
    result["pending"] = scanned["pending"]
    result["problems"] = scanned["problems"]
    return result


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

    pending = result.get("pending") or []
    if pending:
        lines.append("## 待识别 / 待采集（缺背标照片或缺 OCR 文本，暂不计入判定）")
        lines.append("")
        for item in pending:
            lines.append(f"- `{item['sku']}`（{item['name']}）：{item['reason']}")
            if item.get("image"):
                lines.append(f"  - 原图：`{item['image']}`")
        lines.append("")

    problems = result.get("problems") or []
    if problems:
        lines.append("## 配对失败（文件命名冲突或元数据损坏，未参与判定）")
        lines.append("")
        for item in problems:
            lines.append(f"- `{item['sku']}`：{item['reason']}")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="src.ocr_batch", description="批量背标 OCR 结果表")
    parser.add_argument("--input", help="JSON 数组，或 {entries:[...]}")
    parser.add_argument(
        "--input-dir",
        help="扫目录模式：按 <sku>.jpg + <sku>.txt（可选 <sku>.json）自动配对后批量判定",
    )
    parser.add_argument("--preset", default="medical-medium")
    parser.add_argument("--mode", default="level_3")
    parser.add_argument("--option", action="append", default=[])
    parser.add_argument("--out", default="")
    parser.add_argument(
        "--todo",
        action="store_true",
        help="为缺图或缺 OCR 文本的 SKU 在输入目录里各写一份背标待核清单 <sku>.md",
    )
    parser.add_argument(
        "--todo-out",
        default="",
        help="指定待核清单输出目录（默认写在 --input-dir 目录里）",
    )
    args = parser.parse_args(argv)

    if bool(args.input) == bool(args.input_dir):
        parser.error("必须且只能给一个：--input（JSON）或 --input-dir（目录）")

    if args.input_dir:
        result = run_scan(args.input_dir, args.preset, args.mode, args.option)
    else:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        entries = raw.get("entries", raw) if isinstance(raw, dict) else raw
        result = run_batch(entries, args.preset, args.mode, args.option)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.out:
        Path(args.out).write_text(
            render_markdown(result, args.preset, args.mode), encoding="utf-8"
        )
    if args.todo or args.todo_out:
        if not args.input_dir:
            parser.error("--todo/--todo-out 只能配合 --input-dir 使用")
        checklists = write_checklists(
            args.input_dir,
            args.todo_out or None,
            args.preset,
            args.mode,
            today=__import__("datetime").date.today().isoformat(),
        )
        import sys

        print(json.dumps({"checklists": checklists}, ensure_ascii=False), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
