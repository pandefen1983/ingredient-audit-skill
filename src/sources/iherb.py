"""iHerb（联盟 feed / 详情页采集）adapter.

iHerb 没有公开商品搜索 API，通常通过联盟商品 feed 或页面采集获取。商品页会
列出 Ingredients / Supplement Facts / Other Ingredients，采集到原文时可判 A 级；
只有标题卖点时仍按宣称处理。
"""

from __future__ import annotations

from typing import Any

from ._collected import collected_to_sku, resolve_url
from .base import Sku

PLATFORM = "iherb"
_URL = "https://www.iherb.com/pr/{id}"


def to_sku(raw: dict[str, Any]) -> Sku:
    return collected_to_sku(
        PLATFORM,
        raw,
        url=resolve_url(raw, _URL),
        trusted_default=True,
        note="iHerb 联盟 feed/详情页字段；须区分 Ingredients 与 Other Ingredients 两栅",
    )
