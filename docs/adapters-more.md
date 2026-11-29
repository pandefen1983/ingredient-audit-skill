# 第二批平台 adapter（7 个）

`src/sources/` 统一对外只暴露一个 `Sku`，但各平台的数据来路差别很大。这一批平台有一个共性：**都没有可直接调用的公开商品搜索 API**（或只有面向商家/联盟的受限接口），能拿到的是一份“采集/联盟返回的 JSON”。所以这 7 个 adapter 只做字段归一，不发请求，也不从标题里编配料。

## 清单

| 平台 key | 名称 | 数据来路 | 默认证据上限 | 说明 |
|---|---|---|---|---|
| `pdd` | 拼多多 | 多多进宝 `pdd.ddk.goods.search` / 商品页采集 | D（未声明时 C/D） | 联盟只给标题、券后价、销量、佣金，无配料 |
| `1688` | 1688 | 阿里开放平台 `alibaba.item.search` / 页面采集 | D | 需企业主体与 appkey；给批发价区间与起订量 |
| `xhs` | 小红书 | 商品页/笔记采集 | D | 无第三方商品搜索接口；配料几乎都在图片里 |
| `amazon` | Amazon | PA-API 5.0 / 详情页采集 | A（有 Ingredients 原文时） | 站点由 `marketplace` 决定（`de` → amazon.de） |
| `iherb` | iHerb | 联盟 feed / 详情页采集 | A（有 Ingredients 原文时） | 要分清 Ingredients 与 Other Ingredients 两栅 |
| `kuaituantuan` | 快团团 | 分享卡片/截图采集 | D | 无公开 API、无稳定链接，`url` 只保留分享链接 |
| `brand_site` | 品牌官网 | 逐站点采集 | A | 最适合当证据源，但官网配方 ≠ 该批次实拍 |

## 证据分级规则（`src/sources/_collected.py`）

三种情况，只有一个地方做判断：

1. 采集时显式声明 `evidence_type`（`A`/`B`/`C`/`D`）→ **按声明走**；
2. 有配料原文但没声明 → 详情页通常给配料的平台（Amazon / iHerb / 品牌官网）记 **A**，其余记 **C**；
3. 没有配料原文，或原文是“详见详情”“见包装”这类占位 → **D**。

C 和 D 都进不了 `auditor`，一律 `UNVERIFIED`。这正好挡住“标题写纯荞麦、实际掺大豆”的误判。

## 用法

```python
from src.sources import ADAPTERS, pdd_to_sku, brand_site_to_sku

sku = pdd_to_sku({"goods_id": "123", "goods_name": "纯荞麦面条 500g", "min_price": "12.90"})
sku.evidence_type  # D

official = brand_site_to_sku({
    "brand": "Acme",
    "url": "https://acme.example.com/p/1",
    "配料表": "荞麦粉、生活饮用水",
    "evidence_type": "A",
})
```

抓到的 payload 直接塞缓存，`--report` 就会自动带上这些平台：

```python
from src.recall import SkuCache
cache = SkuCache(".cache/recall.sqlite3")
cache.upsert_sku("pdd", "123", raw_payload, "D")
```

```bash
python -m src.recall.run --query 面条 --report --platform pdd,amazon,brand_site
```

## 召回层

`config/platforms.yaml` 里这 7 个平台只配了 `request_interval_seconds`，`category` 为空、`price_bands` 为空：**关键词召回照常生成**，类目遍历自动跳过（它们没有可靠的公开类目树）。所以 `python -m src.recall.run --query 面条 --platform pdd --summary` 会给出 tier1/tier3 查询，`categories` 为空。

## 边界

- **不发 HTTP**。想真抓，需要浏览器 Agent 按计划执行，或自己写联盟/开放平台客户端把结果喂给 `SkuCache`。
- **不绕过风控**。拼多多、1688、小红书、Amazon 都不走验证码对抗路线。
- **快团团是特例**：只能拿到分享卡片，`url` 可能为空，报告里应标注“需分享链接或截图复核”。
