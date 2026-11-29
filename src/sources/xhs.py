"""小红书（商品笔记/店铺采集）adapter.

小红书没有面向第三方的商品搜索开放接口：开放平台只服务于商家与服务商，
蒲公英是投放平台。能拿到的通常是从商品页或笔记采集的字段（标题、价格、
店铺、图片），配料表几乎总在图片里，需 OCR 产出 B 级证据。
"""

from __future__ import annotations

from typing import Any

from ._collected import collected_to_sku, resolve_url
from .base import Sku

PLATFORM = "xhs"
_URL = "https://www.xiaohongshu.com/goods-detail/{id}"


def to_sku(raw: dict[str, Any]) -> Sku:
    return collected_to_sku(
        PLATFORM,
        raw,
        url=resolve_url(raw, _URL),
        trusted_default=False,
        note="小红书商品页/笔记采集字段；配料多在图片中，需 OCR",
    )
