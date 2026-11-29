"""Shared normaliser for marketplaces without a fixed public product API.

快团团 / 拼多多 / 1688 / 小红书 / Amazon / iHerb / 品牌官网 differ in transport
(a WeChat group-buy mini app, an affiliate API, an open-platform API, a scraped
page, an official product page), but they share the same problem: whatever we
know about a SKU arrives as **collected JSON** — from a browser agent, an
affiliate feed, an open-platform response, or a manual paste.

So these adapters only normalise a payload. They never fetch, and they never
invent ingredients.

Evidence rules (the single place that decides, shared by every platform here):

* the collector declares ``evidence_type`` -> trust the declaration;
* no declaration but structured ingredient text -> A on a page we know
  publishes the label (``trusted_default=True``: iHerb / Amazon detail /
  brand site), otherwise C (claim only, cannot PASS/FAIL);
* no ingredient text -> D.
"""

from __future__ import annotations

from typing import Any

from .base import (
    EvidenceType,
    Sku,
    SkuDraft,
    make_sku,
    normalize_ingredient,
    parse_evidence,
    pick,
)

COMMON_ID_KEYS = ("sku_id", "goods_id", "item_id", "offer_id", "asin", "product_id", "id")
TITLE_KEYS = ("title", "goods_name", "item_name", "product_name", "商品名称", "subject")
PRICE_KEYS = ("price", "sale_price", "min_price", "current_price", "团购价", "zk_final_price")
SPEC_KEYS = ("spec", "net_weight", "规格", "净含量", "size", "unit", "weight")
INGREDIENT_KEYS = ("配料表", "ingredients", "ingredient_text", "配料", "ingredient_list")
URL_KEYS = ("url", "link", "detail_url", "product_url", "share_url")


def identifier(raw: dict[str, Any]) -> str:
    """Platform-side id, whatever the payload decided to call it."""
    return str(pick(raw, *COMMON_ID_KEYS) or "")


def resolve_url(raw: dict[str, Any], template: str = "") -> str:
    """Explicit link wins; otherwise build one from the id when possible."""
    explicit = pick(raw, *URL_KEYS)
    if explicit:
        return str(explicit)
    ident = identifier(raw)
    if not ident or not template:
        return ""
    return template.format(id=ident)


def collected_to_sku(
    platform: str,
    raw: dict[str, Any],
    *,
    url: str = "",
    trusted_default: bool = False,
    note: str = "",
    assumes: str = "",
) -> Sku:
    """Turn a collected payload into a :class:`Sku` with an honest grade."""
    # Normalise first, so placeholders ("详见详情") behave exactly like "no text".
    ingredient = normalize_ingredient(pick(raw, *INGREDIENT_KEYS))
    declared = raw.get("evidence_type") or raw.get("evidence")
    if declared is not None:
        evidence = parse_evidence(declared)
    elif ingredient is not None:
        evidence = EvidenceType.A if trusted_default else EvidenceType.C
    else:
        evidence = EvidenceType.D

    pieces = [note] if note else []
    if ingredient is None:
        pieces.append("未取得配料表，需详情页原文或包装实拍 OCR 补证")
    elif evidence is EvidenceType.C:
        pieces.append("配料文字来自标题/主图宣称，非详情页原文，不能据此判 PASS/FAIL")
    if assumes:
        pieces.append(f"假设：{assumes}")
    evidence_note = "；".join(pieces)

    return make_sku(
        SkuDraft(
            platform=platform,
            sku_id=identifier(raw) or str(pick(raw, *TITLE_KEYS) or ""),
            title=pick(raw, *TITLE_KEYS) or "",
            price=pick(raw, *PRICE_KEYS) or pick(raw, "price_info"),
            spec=pick(raw, *SPEC_KEYS) or "",
            ingredient_text=ingredient,
            evidence_type=evidence,
            url=url,
            evidence_note=evidence_note,
            checked_at=pick(raw, "checked_at", "collected_at", "fetched_at") or "",
            raw=raw,
        )
    )
