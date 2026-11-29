"""快团团（微信社群团购小程序）adapter.

快团团没有公开商品 API，也没有稳定的网页商品链接：商品只存在于分享卡片与
小程序页面，大部分商品只能通过截图/分享链接进入。配料表几乎从不结构化
给出，因此默认 D 级；如采集到详情页原文，请显式传 ``evidence_type``。
"""

from __future__ import annotations

from typing import Any

from ._collected import collected_to_sku, resolve_url
from .base import Sku

PLATFORM = "kuaituantuan"


def to_sku(raw: dict[str, Any]) -> Sku:
    return collected_to_sku(
        PLATFORM,
        raw,
        # No stable URL template: keep only the share link the collector captured.
        url=resolve_url(raw, ""),
        trusted_default=False,
        note="快团团无公开商品链接，仅保留分享卡片链接/截图；配料通常缺失",
    )
