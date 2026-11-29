"""品牌官网（brand.com 商品页采集）adapter.

品牌官网是最适合当证据源的渠道：产品页通常直接给出完整配料表与过敏原声明，
且不依赖第三方接口。代价是每家站点结构不同，采集器需要按站点适配；这里只
负责把采集结果落成统一 ``Sku``，并默认按 A 级对待（有配料原文时）。

注意：官网给的是品牌自述，不等于该批次实拍；仍建议提示用户收货后核对实物标签。
"""

from __future__ import annotations

from typing import Any

from ._collected import collected_to_sku, resolve_url
from .base import Sku

PLATFORM = "brand_site"


def to_sku(raw: dict[str, Any]) -> Sku:
    brand = str(raw.get("brand") or "").strip()
    return collected_to_sku(
        PLATFORM,
        raw,
        # Brand sites have no id convention: the collector must supply the URL.
        url=resolve_url(raw, ""),
        trusted_default=True,
        note=f"{brand} 官网商品页" if brand else "品牌官网商品页",
        assumes="官网配方与在售实物一致" if brand else "",
    )
