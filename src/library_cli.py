"""``label-library``：本地商品库的命令行入口。

    label-library stats
    label-library find 莜麦 --verdict PASS --preset gluten-free
    label-library pass gluten-free --mode strict --since 30
    label-library export 清单.csv --verdict PASS
    label-library price jd 100012043978
    label-library add results.json     # pipeline 输出的 {"results": [...]}
    label-library recommend 推荐清单.json --tag 安东尼推荐产品 --priority 100
    label-library find 猫爪草 --tag 安东尼推荐产品

默认库文件 ``~/.anliao-food-search/library.sqlite3``，可用 ``--db`` 或
环境变量 ``ANLIAO_LIB`` 指向别处。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .library import DEFAULT_PATH, ProductLibrary


def _print_rows(rows: list[dict], as_json: bool) -> None:
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        print("（本地库没有匹配的条目）")
        return
    for row in rows:
        price = row.get("price_per_500g") or row.get("price")
        price_text = "" if price is None else f" | ¥{float(price):.2f}"
        flag = "（配料已变，需重判）" if row.get("stale_audit") else ""
        star = f"★{row['source_tag']} " if row.get("source_tag") else ""
        print(
            f"{star}{row.get('verdict') or '-':<10} {row.get('platform') or '':<6} "
            f"{row.get('title', row.get('sku_id', ''))[:40]}{price_text}{flag}"
        )
        if row.get("url"):
            print(f"           {row['url']}")
        if row.get("reason"):
            print(f"           依据：{row['reason'][:100]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="label-library", description="本地已核实商品库")
    parser.add_argument("--db", default=str(DEFAULT_PATH), help="SQLite 文件路径")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("stats", help="库内总览")

    find = sub.add_parser("find", help="按关键词/结论/规则筛库")
    find.add_argument("keyword", nargs="?", default=None)
    find.add_argument("--verdict", choices=["PASS", "WARN", "FAIL", "UNVERIFIED"])
    find.add_argument("--preset")
    find.add_argument("--mode")
    find.add_argument("--tag", help="按推荐备注筛（如 安东尼推荐产品）")
    find.add_argument("--since", type=int, dest="since_days", metavar="DAYS")
    find.add_argument("--limit", type=int, default=50)

    passing = sub.add_parser("pass", help="列出可直接用的 PASS 清单（仅 A/B 级证据）")
    passing.add_argument("preset", nargs="?", default=None)
    passing.add_argument("--mode")
    passing.add_argument("--since", type=int, dest="since_days", metavar="DAYS")
    passing.add_argument("--limit", type=int, default=100)

    export = sub.add_parser("export", help="导出 CSV 清单")
    export.add_argument("path")
    export.add_argument("--verdict")
    export.add_argument("--preset")
    export.add_argument("--mode")

    stale = sub.add_parser("stale", help="列出需要重判的条目")
    stale.add_argument("--hours", type=int, default=24)

    price = sub.add_parser("price", help="查看某款商品的价格历史")
    price.add_argument("platform")
    price.add_argument("sku_id")

    rec = sub.add_parser("recommend", help="导入推荐清单（品牌目录），条目带推荐备注并置顶")
    rec.add_argument("path", help="JSON 文件；- 表示 stdin")
    rec.add_argument("--tag", default=None, help="覆盖清单里的推荐备注")
    rec.add_argument("--priority", type=int, default=None, help="覆盖优先级（越大越靠前）")

    add = sub.add_parser("add", help="导入 pipeline 结果（{\"results\": [...]}）")
    add.add_argument("path", help="JSON 文件；- 表示 stdin")

    args = parser.parse_args(argv)
    with ProductLibrary(args.db) as library:
        if args.command == "stats":
            print(json.dumps(library.stats(), ensure_ascii=False, indent=2))
        elif args.command == "find":
            _print_rows(
                library.find(
                    args.keyword,
                    verdict=args.verdict,
                    preset=args.preset,
                    mode=args.mode,
                    tag=args.tag,
                    since_days=args.since_days,
                    limit=args.limit,
                ),
                args.json,
            )
        elif args.command == "pass":
            _print_rows(
                library.verified(
                    args.preset, args.mode, args.since_days, args.limit
                ),
                args.json,
            )
        elif args.command == "export":
            count = library.export_csv(
                args.path, verdict=args.verdict, preset=args.preset, mode=args.mode
            )
            print(f"已导出 {count} 条 → {Path(args.path)}")
        elif args.command == "stale":
            _print_rows(library.stale(args.hours), args.json)
        elif args.command == "price":
            print(json.dumps(library.price_history(args.platform, args.sku_id), ensure_ascii=False, indent=2))
        elif args.command == "recommend":
            raw = sys.stdin.read() if args.path == "-" else Path(args.path).read_text(encoding="utf-8")
            counts = library.seed_catalog(json.loads(raw), tag=args.tag, priority=args.priority)
            print(json.dumps(counts, ensure_ascii=False))
        elif args.command == "add":
            raw = sys.stdin.read() if args.path == "-" else Path(args.path).read_text(encoding="utf-8")
            payload = json.loads(raw)
            results = payload.get("results", payload) if isinstance(payload, dict) else payload
            counts = library.ingest_many(results)
            print(json.dumps(counts, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
