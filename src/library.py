"""本地商品库：把召回过的 SKU、判定结果和价格快照落到一个 SQLite 文件里。

设计上的三条硬约束：

1. **只存证据，不存猜测。** 配料表原文和证据等级（A/B/C/D）一起落库，
   没有 A/B 级证据的商品永远是 ``UNVERIFIED``，不会因为“看起来像”就变成 PASS。
2. **判定可重跑。** 同一款商品会被 gluten-free、medical-medium 等不同预设反复判定，
   所以 audits 按 ``(platform, sku_id, preset, mode)`` 各存一条最新记录，
   换规则时不必重新抓页面。
3. **配料变了要能发现。** 商品详情页的配料表会被商家改掉，落库时记下
   ``ingredient_hash``；读出来时一旦和当前原文不一致，就标 ``stale_audit=True``，
   提醒重判而不是拿旧结论骗人。

只依赖标准库（``sqlite3``），文件默认在
``~/.anliao-food-search/library.sqlite3``，可用环境变量 ``ANLIAO_LIB`` 覆盖。
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import sqlite3
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

DEFAULT_PATH = Path(
    os.environ.get("ANLIAO_LIB")
    or (Path.home() / ".anliao-food-search" / "library.sqlite3")
)

TRUSTED_EVIDENCE = ("A", "B")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    platform       TEXT NOT NULL,
    sku_id         TEXT NOT NULL,
    title          TEXT NOT NULL DEFAULT '',
    url            TEXT NOT NULL DEFAULT '',
    shop           TEXT NOT NULL DEFAULT '',
    spec           TEXT NOT NULL DEFAULT '',
    ingredient_text TEXT NOT NULL DEFAULT '',
    ingredient_hash TEXT NOT NULL DEFAULT '',
    evidence_type  TEXT NOT NULL DEFAULT 'D',
    evidence_note  TEXT NOT NULL DEFAULT '',
    source_tag     TEXT NOT NULL DEFAULT '',
    priority       INTEGER NOT NULL DEFAULT 0,
    channel        TEXT NOT NULL DEFAULT '',
    category       TEXT NOT NULL DEFAULT '',
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    PRIMARY KEY (platform, sku_id)
);
CREATE TABLE IF NOT EXISTS audits (
    platform       TEXT NOT NULL,
    sku_id         TEXT NOT NULL,
    preset         TEXT NOT NULL DEFAULT '',
    mode           TEXT NOT NULL DEFAULT '',
    options        TEXT NOT NULL DEFAULT '[]',
    verdict        TEXT NOT NULL,
    reason         TEXT NOT NULL DEFAULT '',
    evidence_type  TEXT NOT NULL DEFAULT 'D',
    ingredient_hash TEXT NOT NULL DEFAULT '',
    audited_at     TEXT NOT NULL,
    PRIMARY KEY (platform, sku_id, preset, mode)
);
CREATE TABLE IF NOT EXISTS prices (
    platform      TEXT NOT NULL,
    sku_id        TEXT NOT NULL,
    price         REAL,
    spec          TEXT NOT NULL DEFAULT '',
    price_per_500g REAL,
    captured_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audits_verdict ON audits (verdict, preset);
CREATE INDEX IF NOT EXISTS idx_prices_sku ON prices (platform, sku_id);
"""


def _stamp(at: datetime | None = None) -> str:
    return (at or datetime.now(timezone.utc)).isoformat(timespec="seconds")


def _clean(text: Any) -> str:
    """原样保留字段文本（只去首尾空白），用于展示和回查。"""
    return str(text or "").strip()


def _normalize(text: Any) -> str:
    """归一化后再比较：全角/半角、异体写法的差异不能被当成“配料变了”。"""
    return unicodedata.normalize("NFKC", str(text or "")).strip()


def _hash(text: Any) -> str:
    digest = hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()
    return digest[:16]


def _reasons(result: dict[str, Any]) -> str:
    audit = result.get("audit") or {}
    findings = [*(audit.get("failures") or []), *(audit.get("warnings") or [])]
    parts = [f"{item.get('match') or '缺失信息'}：{item.get('reason', '')}" for item in findings]
    return "；".join(parts) or str(result.get("reason") or "")


class ProductLibrary:
    """一个薄薄的 SQLite 封装，方法都返回普通 dict，方便直接喂给报告。"""

    def __init__(self, path: Path | str = DEFAULT_PATH) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    _EXTRA_COLUMNS = (
        ("source_tag", "TEXT NOT NULL DEFAULT ''"),
        ("priority", "INTEGER NOT NULL DEFAULT 0"),
        ("channel", "TEXT NOT NULL DEFAULT ''"),
        ("category", "TEXT NOT NULL DEFAULT ''"),
    )

    def _init_schema(self) -> None:
        self.conn.executescript(_SCHEMA)
        # 老库平滑升级：缺列就补列，不重建表、不丢历史
        existing = {row[1] for row in self.conn.execute("PRAGMA table_info(products)")}
        for name, decl in self._EXTRA_COLUMNS:
            if name not in existing:
                self.conn.execute(f"ALTER TABLE products ADD COLUMN {name} {decl}")
        self.conn.commit()

    # ------------------------------------------------ 写入

    def record_product(
        self,
        platform: str,
        sku_id: str,
        *,
        title: str = "",
        url: str = "",
        shop: str = "",
        spec: str = "",
        ingredient_text: str = "",
        evidence_type: str = "D",
        evidence_note: str = "",
        source_tag: str = "",
        priority: int = 0,
        channel: str = "",
        category: str = "",
        at: datetime | None = None,
    ) -> str:
        """只登记商品本身（不吃判定），返回最新的配料哈希。

        召回时就该调用它：先把搜到的 SKU 和详情页原文存下来，判定可以晚点再补。
        如果之后详情页配料变了、却没有人重判，读出来就会标 ``stale_audit=True``。
        """
        platform = _clean(platform)
        sku_id = _clean(sku_id)
        if not platform or not sku_id:
            raise ValueError("record_product 需要 platform 与 sku_id")
        stamp = _stamp(at)
        ingredients = _clean(ingredient_text)
        ing_hash = _hash(ingredients) if ingredients else ""

        row = self.conn.execute(
            "SELECT title, url, shop, first_seen FROM products WHERE platform = ? AND sku_id = ?",
            (platform, sku_id),
        ).fetchone()
        # 旧记录里的链接比新消息更完整时不要抹掉
        preserved_title = _clean(title) or (row["title"] if row else "")
        preserved_url = _clean(url) or (row["url"] if row else "")
        preserved_shop = _clean(shop) or (row["shop"] if row else "")
        first_seen = row["first_seen"] if row else stamp

        self.conn.execute(
            """
            INSERT INTO products (platform, sku_id, title, url, shop, spec, ingredient_text,
                                  ingredient_hash, evidence_type, evidence_note, source_tag,
                                  priority, channel, category, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(platform, sku_id) DO UPDATE SET
                title = excluded.title,
                url = excluded.url,
                shop = excluded.shop,
                spec = excluded.spec,
                ingredient_text = excluded.ingredient_text,
                ingredient_hash = excluded.ingredient_hash,
                evidence_type = excluded.evidence_type,
                evidence_note = excluded.evidence_note,
                source_tag = CASE WHEN excluded.source_tag != '' THEN excluded.source_tag
                                  ELSE products.source_tag END,
                priority = CASE WHEN excluded.priority > 0 THEN excluded.priority
                                ELSE products.priority END,
                channel = CASE WHEN excluded.channel != '' THEN excluded.channel
                               ELSE products.channel END,
                category = CASE WHEN excluded.category != '' THEN excluded.category
                                ELSE products.category END,
                last_seen = excluded.last_seen
            """,
            (
                platform, sku_id, preserved_title, preserved_url, preserved_shop,
                _clean(spec), ingredients, ing_hash,
                _clean(evidence_type).upper(), _clean(evidence_note),
                _clean(source_tag), int(priority or 0), _clean(channel), _clean(category),
                first_seen, stamp,
            ),
        )
        self.conn.commit()
        return ing_hash

    def record_result(self, result: dict[str, Any], at: datetime | None = None) -> dict[str, Any]:
        """把一次 ``audit_sku`` / ``build_report`` 的结果落库，返回写入了什么。"""
        sku = result.get("sku") or {}
        evidence = result.get("evidence") or {}
        platform = _clean(result.get("platform") or sku.get("platform"))
        title = _clean(result.get("title") or sku.get("title"))
        sku_id = _clean(result.get("sku_id") or sku.get("sku_id") or title)
        if not platform or not sku_id:
            raise ValueError("record_result 需要 platform 与 sku_id（或至少一个 title）")

        ingredients = _clean(evidence.get("ingredient_text") or sku.get("ingredient_text"))
        spec = _clean(sku.get("spec"))
        evidence_type = _clean(result.get("evidence_type") or sku.get("evidence_type") or "D").upper()
        verdict = _clean(result.get("conclusion") or "UNVERIFIED").upper()
        preset = _clean(result.get("preset"))
        mode = _clean(result.get("mode"))
        options = json.dumps(result.get("options") or [], ensure_ascii=False)
        stamp = _stamp(at)
        ing_hash = self.record_product(
            platform,
            sku_id,
            title=title,
            url=_clean(sku.get("url") or evidence.get("url")),
            shop=_clean(sku.get("shop") or result.get("shop")),
            spec=_clean(sku.get("spec")),
            ingredient_text=ingredients,
            evidence_type=evidence_type,
            evidence_note=_clean(evidence.get("note") or sku.get("evidence_note")),
            at=at,
        )
        self.conn.execute(
            """
            INSERT INTO audits (platform, sku_id, preset, mode, options, verdict, reason,
                                evidence_type, ingredient_hash, audited_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(platform, sku_id, preset, mode) DO UPDATE SET
                options = excluded.options,
                verdict = excluded.verdict,
                reason = excluded.reason,
                evidence_type = excluded.evidence_type,
                ingredient_hash = excluded.ingredient_hash,
                audited_at = excluded.audited_at
            """,
            (platform, sku_id, preset, mode, options, verdict, _reasons(result),
             evidence_type, ing_hash, stamp),
        )

        price = sku.get("price")
        pricing = result.get("pricing") or {}
        per_500 = pricing.get("price_per_500g") if isinstance(pricing, dict) else None
        if price is not None:
            self.conn.execute(
                "INSERT INTO prices (platform, sku_id, price, spec, price_per_500g, captured_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (platform, sku_id, float(price), spec, per_500, stamp),
            )

        self.conn.commit()
        return {
            "platform": platform,
            "sku_id": sku_id,
            "verdict": verdict,
            "evidence_type": evidence_type,
            "verified": evidence_type in TRUSTED_EVIDENCE and verdict != "UNVERIFIED",
            "price_recorded": price is not None,
        }

    def record_price(
        self,
        platform: str,
        sku_id: str,
        price: float | None,
        spec: str = "",
        price_per_500g: float | None = None,
        at: datetime | None = None,
    ) -> None:
        """只追加价格快照，用于看涨跌；不覆盖历史。"""
        if price is None:
            return
        self.conn.execute(
            "INSERT INTO prices (platform, sku_id, price, spec, price_per_500g, captured_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (platform, sku_id, float(price), _clean(spec), price_per_500g, _stamp(at)),
        )
        self.conn.commit()

    def seed_catalog(
        self,
        payload: dict[str, Any] | Iterable[dict[str, Any]],
        *,
        tag: str | None = None,
        priority: int | None = None,
        at: datetime | None = None,
    ) -> dict[str, int]:
        """把一份“推荐清单”灌进库：只登记商品与购买渠道，不做配料判定。

        收 ``{"tag": ..., "priority": ..., "items": [...]}`` 或直接收 items 列表。
        每条至少给 ``name_cn``，可带 name_en/brand/category/platform/store/
        channel_raw/buy_search_url。清单里的条目证据等级一律记 ``D``——
        来源是“某人推荐”，不等于配料已核验，不能冒充 A/B 级证据。
        """
        if isinstance(payload, dict):
            items = payload.get("items") or []
            tag = tag or _clean(payload.get("tag"))
            priority = priority if priority is not None else payload.get("priority")
        else:
            items = list(payload)
        tag = _clean(tag) or "推荐清单"
        prio = int(priority or 0)
        counts = {"inserted": 0, "updated": 0, "skipped": 0}
        for item in items:
            name_cn = _clean(item.get("name_cn") or item.get("title"))
            if not name_cn:
                counts["skipped"] += 1
                continue
            name_en = _clean(item.get("name_en"))
            brand = _clean(item.get("brand"))
            platform = _clean(item.get("platform")) or "推荐清单"
            sku_id = "rec-" + _hash(f"{name_cn}|{brand}|{platform}")
            existed = self.conn.execute(
                "SELECT 1 FROM products WHERE platform = ? AND sku_id = ?",
                (platform, sku_id),
            ).fetchone()
            channel = " ".join(x for x in (platform, _clean(item.get("store"))) if x)
            title = f"{name_cn}｜{name_en}" if name_en else name_cn
            self.record_product(
                platform,
                sku_id,
                title=title,
                url=_clean(item.get("buy_search_url")),
                shop=_clean(item.get("store")),
                spec=_clean(item.get("spec")),
                evidence_type="D",
                evidence_note=_clean(item.get("channel_raw")),
                source_tag=tag,
                priority=prio,
                channel=channel,
                category=_clean(item.get("category")),
                at=at,
            )
            counts["updated" if existed else "inserted"] += 1
        return counts

    def mark_recommended(
        self,
        platform: str,
        sku_id: str,
        *,
        tag: str = "安东尼推荐产品",
        priority: int = 100,
        channel: str = "",
    ) -> bool:
        """给库里已存在的商品打“推荐”标记：之后 ``find`` 会把它排到最前。"""
        row = self.conn.execute(
            "SELECT 1 FROM products WHERE platform = ? AND sku_id = ?",
            (_clean(platform), _clean(sku_id)),
        ).fetchone()
        if not row:
            return False
        self.conn.execute(
            "UPDATE products SET source_tag = ?, priority = ?,"
            " channel = CASE WHEN ? != '' THEN ? ELSE channel END"
            " WHERE platform = ? AND sku_id = ?",
            (_clean(tag), int(priority), _clean(channel), _clean(channel),
             _clean(platform), _clean(sku_id)),
        )
        self.conn.commit()
        return True

    def ingest_many(self, results: Iterable[dict[str, Any]]) -> dict[str, int]:
        counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "UNVERIFIED": 0}
        for result in results:
            written = self.record_result(result)
            counts[written["verdict"]] = counts.get(written["verdict"], 0) + 1
        return counts

    # ------------------------------------------------ 读取

    _COLUMNS = (
        " p.platform, p.sku_id, p.title, p.url, p.shop, p.spec, p.ingredient_text,"
        " p.ingredient_hash, p.evidence_type, p.source_tag, p.priority, p.channel, p.category,"
        " p.first_seen, p.last_seen,"
        " a.verdict, a.preset, a.mode, a.reason, a.audited_at,"
        " a.ingredient_hash AS audit_ingredient_hash,"
        " z.price, z.price_per_500g, z.captured_at AS price_at"
    )
    _LATEST_PRICE = (
        " LEFT JOIN prices z ON z.platform = p.platform AND z.sku_id = p.sku_id"
        " AND z.rowid = (SELECT MAX(y.rowid) FROM prices y"
        "               WHERE y.platform = p.platform AND y.sku_id = p.sku_id)"
    )

    def _sql(self, preset: str | None = None, mode: str | None = None) -> tuple[str, list[Any]]:
        """拼查询骨架。指定 preset/mode 时取“该规则下的最新一次判定”，
        否则取最近任何一条判定——同一款商品在不同预设下的结论可以并存。"""
        join = (
            " LEFT JOIN audits a ON a.platform = p.platform AND a.sku_id = p.sku_id"
            " AND a.rowid = (SELECT MAX(x.rowid) FROM audits x"
            "   WHERE x.platform = p.platform AND x.sku_id = p.sku_id"
        )
        params: list[Any] = []
        if preset:
            join += " AND x.preset = ?"
            params.append(preset)
        if mode:
            join += " AND x.mode = ?"
            params.append(mode)
        join += ")" + self._LATEST_PRICE
        return "SELECT" + self._COLUMNS + " FROM products p" + join, params

    def _rows(self, sql: str, params: Iterable[Any]) -> list[dict[str, Any]]:
        rows = self.conn.execute(sql, tuple(params)).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = {key: row[key] for key in row.keys()}
            item["stale_audit"] = bool(
                item.get("ingredient_hash")
                and item.get("audit_ingredient_hash")
                and item["ingredient_hash"] != item["audit_ingredient_hash"]
            )
            item.pop("audit_ingredient_hash", None)
            out.append(item)
        return out

    def find(
        self,
        keyword: str | None = None,
        *,
        verdict: str | None = None,
        preset: str | None = None,
        mode: str | None = None,
        trusted_only: bool = False,
        tag: str | None = None,
        since_days: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """按关键词/结论/预设筛本地库；关键词同时匹配标题与配料表原文。"""
        sql, params = self._sql(preset, mode)
        where: list[str] = []
        if keyword:
            where.append("(p.title LIKE ? OR p.ingredient_text LIKE ? OR p.shop LIKE ?)")
            pattern = f"%{_clean(keyword)}%"
            params += [pattern, pattern, pattern]
        if verdict:
            where.append("a.verdict = ?")
            params.append(verdict.upper())
        if trusted_only:
            where.append("p.evidence_type IN ('A', 'B')")
        if tag:
            where.append("p.source_tag = ?")
            params.append(_clean(tag))
        if since_days is not None:
            where.append("p.last_seen >= ?")
            params.append(_stamp(datetime.now(timezone.utc) - timedelta(days=since_days)))
        if where:
            sql += " WHERE " + " AND ".join(where)
        # 推荐来源（安东尼推荐等）永远置顶，其余按最近出现排序
        sql += " ORDER BY p.priority DESC, p.last_seen DESC LIMIT ?"
        params.append(int(limit))
        return self._rows(sql, params)

    def verified(
        self,
        preset: str | None = None,
        mode: str | None = None,
        since_days: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """可直接拿来报价的清单：有 A/B 级证据且判为 PASS。"""
        return self.find(
            verdict="PASS",
            preset=preset,
            mode=mode,
            trusted_only=True,
            since_days=since_days,
            limit=limit,
        )

    def lookup(self, platform: str, sku_id: str) -> dict[str, Any] | None:
        sql, params = self._sql()
        rows = self._rows(
            sql + " WHERE p.platform = ? AND p.sku_id = ?",
            [*params, _clean(platform), _clean(sku_id)],
        )
        return rows[0] if rows else None

    def stale(self, hours: int = 24, limit: int = 100) -> list[dict[str, Any]]:
        """超过 N 小时没重判、或配料表已变过的条目。"""
        cutoff = _stamp(datetime.now(timezone.utc) - timedelta(hours=hours))
        rows = self.find(limit=limit)
        return [
            row for row in rows
            if row.get("stale_audit") or not row.get("audited_at") or row["audited_at"] < cutoff
        ]

    def price_history(self, platform: str, sku_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT price, spec, price_per_500g, captured_at FROM prices"
            " WHERE platform = ? AND sku_id = ? ORDER BY captured_at",
            (platform, str(sku_id)),
        ).fetchall()
        return [{key: row[key] for key in row.keys()} for row in rows]

    def stats(self) -> dict[str, Any]:
        products = self.conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        by_platform = self.conn.execute(
            "SELECT platform, COUNT(*) FROM products GROUP BY platform ORDER BY 2 DESC"
        ).fetchall()
        by_verdict = self.conn.execute(
            "SELECT verdict, COUNT(*) FROM audits GROUP BY verdict ORDER BY 2 DESC"
        ).fetchall()
        trusted = self.conn.execute(
            "SELECT COUNT(*) FROM products WHERE evidence_type IN ('A', 'B')"
        ).fetchone()[0]
        price_points = self.conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
        size = self.path.stat().st_size if self.path.exists() and str(self.path) != ":memory:" else 0
        return {
            "products": products,
            "trusted_evidence": trusted,
            "unverified": products - trusted,
            "price_points": price_points,
            "by_platform": {row[0]: row[1] for row in by_platform},
            "by_verdict": {row[0]: row[1] for row in by_verdict},
            "size_bytes": size,
            "path": str(self.path),
        }

    def export_csv(self, path: Path | str, **filters: Any) -> int:
        """导出可发给人看的清单，默认导出全部；参数同 ``find``。"""
        rows = self.find(limit=filters.pop("limit", 10000), **filters)
        columns = [
            ("platform", "平台"), ("sku_id", "商品ID"), ("title", "标题"), ("url", "链接"),
            ("shop", "店铺"), ("spec", "规格"), ("price", "价格"), ("price_per_500g", "单价/斤"),
            ("evidence_type", "证据等级"), ("verdict", "结论"), ("preset", "规则"),
            ("mode", "等级"), ("audited_at", "判定时间"), ("reason", "依据"),
            ("source_tag", "推荐备注"), ("priority", "优先级"), ("category", "品类"),
            ("channel", "购买渠道"), ("ingredient_text", "配料表原文"),
        ]
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow([title for _, title in columns])
            for row in rows:
                writer.writerow([row.get(key, "") for key, _ in columns])
        return len(rows)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "ProductLibrary":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
