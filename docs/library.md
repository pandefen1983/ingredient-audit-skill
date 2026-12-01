# 本地商品库

把搜到、验过的商品沉到一个 SQLite 文件里，下次同类查询先查库，不再重复抓页面。

## 为什么要有它

召回层的老问题是“每跑一次都从零开始”：同一个刀削面关键词，这周搜一遍、下周再搜一遍，页面抓了两次、配料表核了两遍，结论还散落在对话里。本地库解决三件事：

1. **不重复抓**：`(platform, sku_id)` 主键，抓过一次就记下来，重复召回时能算“这轮 180 条，其中 40 条是新的”。
2. **结论可复用**：同一款商品会被 gluten-free、medical-medium 等不同规则反复判，所以判定按 `(platform, sku_id, preset, mode)` 分开存，换规则不用重新抓页面。
3. **价格有历史**：每次判定顺手记一条价格快照，追加不覆盖，可以看“上个月 16.9，现在 18.5”。

## 三条硬约束

- **没有证据就不给结论。** 只有 A/B 级配料证据（详情页配料表或背标 OCR）才会产生 PASS/WARN/FAIL；C/D 级一律 `UNVERIFIED`，不会因为标题像就入库成合格品。
- **配料变了要能发现。** 落库时记 `ingredient_hash`（NFKC 归一化后取 SHA-256 前 16 位）。商家改了详情页、而没人重判时，读出来会标 `stale_audit=True`，提醒重判，不拿旧结论骗人。
- **判定可重跑。** 审计行记着当时的 `ingredient_hash`，所以“结论是冲着哪份配料表下的”永远对得上。

## 表结构

| 表 | 主键 | 存什么 |
| --- | --- | --- |
| `products` | `(platform, sku_id)` | 标题、链接、店铺、规格、配料原文、证据等级、首次/最近出现 |
| `audits` | `(platform, sku_id, preset, mode)` | 结论、依据、选项、证据等级、配料哈希、判定时间 |
| `prices` | 追加式 | 价格、规格、每斤单价、采集时间 |

## 用法

```bash
# 召回/判定结果直接入库（pipeline 输出的 JSON）
label-library add results.json

# 总览：多少条、多少条有可信证据、各平台分布
label-library stats

# 可直接报价的清单（仅 A/B 级证据且 PASS）
label-library pass gluten-free --mode strict --since 30

# 按关键词回查，标题和配料原文都能命中
label-library find 裸燕麦 --verdict WARN

# 导出可发人的 CSV（带链接、证据等级、判定时间、依据）
label-library export 清单.csv --verdict PASS

# 该重判的：超过 24 小时没更新，或配料表已变
label-library stale --hours 24

# 某款商品的价格历史
label-library price jd 100012043978
```

在代码里用：

```python
from src.library import ProductLibrary
from src.pipeline import run_pipeline

with ProductLibrary() as lib:
    bundle = run_pipeline(skus, "gluten-free", library=lib)   # 判定即入库
    for row in lib.verified("gluten-free"):
        print(row["title"], row["price_per_500g"], row["url"])
```

默认库文件：`~/.anliao-food-search/library.sqlite3`；用 `ANLIAO_LIB` 或 `--db` 指到别处。

## 边界

- 库只记录“看到的原文和据此下的结论”，不替代商家改价/改配料的实时核验；`stale` 就是给这件事留的口子。
- 价格是采集时刻的快照，不等于当前售价。
- 判定规则来自 `presets/*.yaml`；库里的历史结论不会随规则更新自动重算，改规则后要 `label-library stale` 圈出来重跑。

## 推荐清单：把「安东尼推荐品牌」放进来并置顶

`products` 表多三列：`source_tag`（推荐备注，如 `安东尼推荐产品`）、`priority`（越大越靠前）、
`channel`（购买渠道）、`category`（品类）。老库启动时会自动补列，不重建表。

```bash
label-library recommend data/anthony-recommended.json   # 灌入 241 条与购买渠道
label-library find 猫爪草                               # 推荐条目自动排第一位
label-library find --tag 安东尼推荐产品                  # 只看推荐清单
label-library export 清单.csv --tag 安东尼推荐产品
```

- 清单条目只登记商品与渠道，证据等级一律 `D`：**“某人推荐”不等于配料已核验**，
  `verified()`（A/B 级证据 + PASS）依旧不会把它们当成已核实商品。
- 已经在库里判定过的商品，用 `mark_recommended(platform, sku_id)` 打标记即可置顶，
  判定结论不会丢。
- `find()` 排序改为 `priority DESC, last_seen DESC`，所以推荐条目永远在搜索结果第一屏。
- 渠道落地到「平台 + 店铺 + 站内搜索 URL」（`buy_search_url`），页面只给到
  「淘宝搜某店 / iherb / 亚马逊」这种粒度时，这就是能点的最近一跳。
