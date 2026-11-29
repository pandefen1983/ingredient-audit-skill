"""1688（阿里开放平台 ``alibaba.item.search`` / 页面采集）adapter.

1688 的商品搜索走阿里开放平台，需要企业主体与 appkey；返回的是批发价区间、
起订量、供应商与 ``detail_url``，没有配料表。因此这批数据默认只能作为召回，
配料证据需回详情页或包装实拍补齐。
"""

from __future__ import annotations

from typing import Any

from ._collected import collected_to_sku, resolve_url
from .base import Sku

PLATFORM = "1688"
_URL = "https://detail.1688.com/offer/{id}.html"


def to_sku(raw: dict[str, Any]) -> Sku:
    return collected_to_sku(
        PLATFORM,
        raw,
        url=resolve_url(raw, _URL),
        trusted_default=False,
        note="1688 批发接口字段；起订量与阶梅价需在详情页核对",
    )
