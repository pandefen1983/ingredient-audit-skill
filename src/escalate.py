"""证据补强（escalation）：把“待核实”候选转成可执行、可限流的客服取证任务。

设计边界（与 SKILL.md 的授权条款保持一致）：
- 本模块只生成话术与任务队列，**不发送任何消息**。真正发送由 Agent 在用户
  已授权且已登录的浏览器会话里执行，或由用户手动复制粘贴。
- 每批最多 MAX_PER_BATCH 个 SKU，单平台每日最多 MAX_PER_PLATFORM_PER_DAY 条，
  同一 SKU 在 COOLDOWN_HOURS 内只问一次；拒绝群发、刷量和多店铺复制粘贴。
- 客服口头答复只能升到 B 级（oral_no_gluten）；只有背标照片经 OCR 回灌
  src.auditor 复核通过，才能升到 A 级。这条是不可绕过的硬规则。
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

DEFAULT_STATE = Path(".cache/escalate_state.json")
MAX_PER_BATCH = 5
MAX_PER_PLATFORM_PER_DAY = 10
COOLDOWN_HOURS = 72

# 证据升级阶梯：答复形态 -> 可采信的最高证据等级
OUTCOME_LEVEL: dict[str, str] = {
    "photo": "A",                # 官方/客服背标照片 -> OCR -> 引擎重新判定
    "user_photo_bound": "A-",    # 公开投稿的自购自拍，且有订单号绑定
    "user_photo_unbound": "B",   # 公开投稿，无订单绑定，只能当线索
    "written_label": "B+",       # 客服发来配料文字/截图，可逐字抄录
    "oral_no_gluten": "B",  # 客服口头说“无麸质/不含小麦”
    "vague": "待核实",       # “放心买”“以包装为准”等无信息量答复
    "no_answer": "待核实",
}

# 这些状态才值得去问客服；已 FAIL 或已完全核实的不问
ASKABLE_STATUSES = {"unverified", "need_verify", "warn", "待核实", "未核实"}

NEED_LABELS = {
    "ingredients": "缺配料表原文",
    "gluten": "缺麸质/含麦声明",
    "warn_detail": "存在需确认的模糊成分",
}

NEED_PRIORITY = {"ingredients": 3, "gluten": 2, "warn_detail": 1}


def build_message(candidate: dict[str, Any]) -> str:
    """生成一条（合并式）首轮询问话术。短、具体、可被客服直接回答。"""
    name = candidate.get("name") or candidate.get("sku") or "这款产品"
    parts = [f"您好，我在考虑买【{name}】，想先确认配料，麻烦帮我一下："]
    parts.append("1）请发一张产品背面包装的配料表照片，能看清品名和净含量；")
    if "gluten" in candidate.get("needs", []):
        parts.append("2）配料里是否含小麦、大麦、黑麦或麸质？是否与含小麦产品共线生产？")
    if "warn_detail" in candidate.get("needs", []):
        parts.append(
            f"3）页面写有「{candidate.get('warn_reason', '该成分')}」，能说明它的具体来源吗？"
        )
    parts.append("如果有第三方检测报告或「无麸质」标识，也麻烦发张照片，谢谢！")
    return "\n".join(parts)


def build_follow_up(candidate: dict[str, Any]) -> str:
    """客服给出“放心买/以包装为准”这类无信息量答复时的追问话术。"""
    name = candidate.get("name") or candidate.get("sku") or "这款产品"
    return (
        f"谢谢，不过我需要确切信息才能判断【{name}】：\n"
        "①配料表照片（或逐字抄录全部配料）；\n"
        "②是否含小麦/大麦/黑麦/麸质的明确答复；\n"
        "如果包装上没有标注，能否帮忙问一下厂家？我这边对麸质比较敏感，谢谢理解。"
    )


def _needs_of(candidate: dict[str, Any]) -> list[str]:
    needs: list[str] = []
    if not (candidate.get("ingredients") or "").strip():
        needs.append("ingredients")
    if candidate.get("preset") in {"gluten-free", "medical-medium"} and not (
        candidate.get("gluten_statement") or ""
    ).strip():
        needs.append("gluten")
    if candidate.get("warn_reason"):
        needs.append("warn_detail")
    return needs or ["ingredients"]


def _priority(needs: list[str]) -> int:
    return max(NEED_PRIORITY.get(n, 0) for n in needs)


def load_state(path: Path = DEFAULT_STATE) -> dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {"skus": {}, "platform_days": {}}


def save_state(state: dict[str, Any], path: Path = DEFAULT_STATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def plan(
    candidates: list[dict[str, Any]],
    max_requests: int = MAX_PER_BATCH,
    state: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """按优先级、冷却期和平台日限额，生成本批取证任务。"""
    state = state if state is not None else load_state()
    now = now if now is not None else time.time()
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    per_platform = {k: dict(v) for k, v in state.get("platform_days", {}).items()}
    for platform, row in per_platform.items():
        if row.get("date") != today:
            per_platform[platform] = {"date": today, "count": 0}

    requests: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    for candidate in candidates:
        sku = str(candidate.get("sku") or candidate.get("name") or "").strip()
        status = str(candidate.get("status") or "unverified")
        if status not in ASKABLE_STATUSES:
            skipped.append({"sku": sku, "reason": f"状态为 {status}，无需取证"})
            continue

        record_row = state.get("skus", {}).get(sku, {})
        last_asked = float(record_row.get("last_asked", 0) or 0)
        if last_asked and (now - last_asked) < COOLDOWN_HOURS * 3600:
            skipped.append({"sku": sku, "reason": f"{COOLDOWN_HOURS}h 冷却期内，已问过"})
            continue

        platform = str(candidate.get("platform") or "unknown")
        row = per_platform.setdefault(platform, {"date": today, "count": 0})
        if row["count"] >= MAX_PER_PLATFORM_PER_DAY:
            skipped.append(
                {"sku": sku, "reason": f"{platform} 今日已达 {MAX_PER_PLATFORM_PER_DAY} 条上限"}
            )
            continue

        needs = _needs_of(candidate)
        task = {
            "sku": sku,
            "name": candidate.get("name", ""),
            "platform": platform,
            "url": candidate.get("url", ""),
            "needs": needs,
            "needs_cn": [NEED_LABELS[n] for n in needs],
            "priority": _priority(needs),
            "evidence_level": record_row.get("level", "待核实"),
            "message": build_message({**candidate, "needs": needs}),
            "follow_up": build_follow_up(candidate),
        }
        requests.append(task)
        row["count"] += 1

    requests.sort(key=lambda r: (-r["priority"], len(r["needs"])))
    requests = requests[:max_requests]
    state["platform_days"] = per_platform

    return {
        "requests": requests,
        "skipped": skipped,
        "limits": {
            "max_per_batch": max_requests,
            "max_per_platform_per_day": MAX_PER_PLATFORM_PER_DAY,
            "cooldown_hours": COOLDOWN_HOURS,
        },
        "note": "本模块只生成话术，不发送消息；须用户明确授权后由 Agent 在已登录会话执行。",
    }


def record(
    sku: str,
    outcome: str,
    state: dict[str, Any] | None = None,
    now: float | None = None,
    note: str = "",
    evidence_path: str = "",
    sku_name: str = "",
) -> dict[str, Any]:
    """登记客服答复，更新证据等级。photo 才可能到 A，且需 OCR 回灌后复核。"""
    if outcome not in OUTCOME_LEVEL:
        raise ValueError(f"unknown outcome: {outcome}; use one of {sorted(OUTCOME_LEVEL)}")
    state = state if state is not None else load_state()
    now = now if now is not None else time.time()
    row = state.setdefault("skus", {}).setdefault(sku, {})
    if sku_name:
        row["name"] = sku_name
    row["last_asked"] = now
    row["outcome"] = outcome
    row["level"] = OUTCOME_LEVEL[outcome]
    row["answered_at"] = now
    if note:
        row["note"] = note
    if evidence_path:
        row["evidence_path"] = evidence_path
    if outcome in {"photo", "user_photo_bound", "user_photo_unbound"}:
        row["requires_ocr_recheck"] = True
    save_state(state)
    return state["skus"][sku]


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# 客服取证任务单",
        "",
        f"共 {len(result['requests'])} 条（上限 {result['limits']['max_per_batch']}）",
        "",
    ]
    for i, task in enumerate(result["requests"], 1):
        lines.append(f"## {i}. {task['name'] or task['sku']}")
        lines.append(
            f"- SKU：`{task['sku']}`　平台：{task['platform']}　证据现状：{task['evidence_level']}"
        )
        if task["url"]:
            lines.append(f"- 链接：{task['url']}")
        lines.append(f"- 缺口：{'、'.join(task['needs_cn'])}")
        lines.append("- 首轮话术：")
        lines.append("```text")
        lines.append(task["message"])
        lines.append("```")
        lines.append("- 追问话术（客服给“放心买/以包装为准”时）：")
        lines.append("```text")
        lines.append(task["follow_up"])
        lines.append("```")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="src.escalate", description="生成/登记客服取证任务")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="从候选 JSON 生成取证任务")
    p.add_argument("--input", required=True, help="候选 JSON：数组或 {candidates:[...]}")
    p.add_argument("--max", type=int, default=MAX_PER_BATCH)
    p.add_argument("--out", default="")
    p.add_argument("--confirm-authorized", action="store_true", help="确认用户已授权联系卖家")

    r = sub.add_parser("record", help="登记客服答复")
    r.add_argument("--sku", required=True)
    r.add_argument("--outcome", required=True, choices=sorted(OUTCOME_LEVEL))
    r.add_argument("--note", default="")
    r.add_argument("--evidence", default="")
    r.add_argument("--name", default="")

    sub.add_parser("status", help="查看已登记 SKU 的证据等级")
    args = parser.parse_args(argv)

    if args.cmd == "plan":
        if not args.confirm_authorized:
            print("拒绝生成：需用户明确授权联系卖家后加 --confirm-authorized")
            return 2
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        candidates = raw.get("candidates", raw) if isinstance(raw, dict) else raw
        result = plan(candidates, max_requests=args.max)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.out:
            Path(args.out).write_text(render_markdown(result), encoding="utf-8")
        return 0

    if args.cmd == "record":
        row = record(
            args.sku,
            args.outcome,
            note=args.note,
            evidence_path=args.evidence,
            sku_name=args.name,
        )
        print(json.dumps(row, ensure_ascii=False, indent=2))
        if args.outcome in {"photo", "user_photo_bound", "user_photo_unbound"}:
            print("提示：photo 仅代表拿到图片，必须 OCR 后回灌 src.auditor 复核才能判 A。")
        return 0

    state = load_state()
    print(json.dumps(state.get("skus", {}), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
