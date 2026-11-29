"""Source adapters: one module per marketplace, one shared :class:`Sku` shape."""

from __future__ import annotations

from .base import EvidenceType, Sku, SkuDraft, Source, make_sku, normalize_ingredient, parse_evidence
from .ali1688 import to_sku as ali1688_to_sku
from .amazon import to_sku as amazon_to_sku
from .brand_site import to_sku as brand_site_to_sku
from .douyin import to_sku as douyin_to_sku
from .iherb import to_sku as iherb_to_sku
from .jd_union import to_sku as jd_to_sku
from .kuaituantuan import to_sku as kuaituantuan_to_sku
from .pdd import to_sku as pdd_to_sku
from .taobao_tbk import to_sku as taobao_to_sku
from .xhs import to_sku as xhs_to_sku

ADAPTERS = {
    "douyin": douyin_to_sku,
    "jd": jd_to_sku,
    "taobao": taobao_to_sku,
    "pdd": pdd_to_sku,
    "1688": ali1688_to_sku,
    "xhs": xhs_to_sku,
    "amazon": amazon_to_sku,
    "iherb": iherb_to_sku,
    "kuaituantuan": kuaituantuan_to_sku,
    "brand_site": brand_site_to_sku,
}

__all__ = [
    "ADAPTERS",
    "EvidenceType",
    "Sku",
    "SkuDraft",
    "Source",
    "ali1688_to_sku",
    "amazon_to_sku",
    "brand_site_to_sku",
    "douyin_to_sku",
    "iherb_to_sku",
    "jd_to_sku",
    "kuaituantuan_to_sku",
    "make_sku",
    "normalize_ingredient",
    "parse_evidence",
    "pdd_to_sku",
    "taobao_to_sku",
    "xhs_to_sku",
]
