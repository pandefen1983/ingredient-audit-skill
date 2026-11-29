"""Amazon（PA-API 5.0 / 详情页采集）adapter.

PA-API 需要联盟账号且有销售门槛，返回标题、价格、卖点、图片，**不含配料表**；
但 Amazon 详情页通常有 Ingredients / Nutrition 段落，采集到原文时可按 A 级处理。
站点由 ``marketplace``（如 ``de`` / ``co.jp`` / ``com``）决定域名。
"""

from __future__ import annotations

from typing import Any

from ._collected import collected_to_sku, resolve_url
from .base import Sku

PLATFORM = "amazon"


def to_sku(raw: dict[str, Any]) -> Sku:
    domain = str(raw.get("marketplace") or raw.get("domain") or "com").strip(".")
    template = f"https://www.amazon.{domain}/dp/{{id}}"
    return collected_to_sku(
        PLATFORM,
        raw,
        url=resolve_url(raw, template),
        trusted_default=True,
        note="Amazon PA-API/详情页字段；配料需 Ingredients 段落原文，卖点文案不算证据",
    )
