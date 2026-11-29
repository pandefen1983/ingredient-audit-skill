"""拼多多（多多进宝 / 商品页采集）adapter.

拼多多没有公开的商品搜索接口，多多进宝 ``pdd.ddk.goods.search`` 只返回标题、
主图、券后价、销量与佣金，**永远不含配料表**。因此本 adapter 处理的是抓取
或联盟返回的 JSON：有配料文字但没有证据声明时按 C 级（宣称）处理。
"""

from __future__ import annotations

from typing import Any

from ._collected import collected_to_sku, resolve_url
from .base import Sku

PLATFORM = "pdd"
_URL = "https://mobile.yangkeduo.com/goods.html?goods_id={id}"


def to_sku(raw: dict[str, Any]) -> Sku:
    return collected_to_sku(
        PLATFORM,
        raw,
        url=resolve_url(raw, _URL),
        trusted_default=False,
        note="拼多多商品卡/多多进宝字段",
    )
