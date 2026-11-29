"""Turn one intent into a budgeted, ordered recall plan.

The plan is a plain data object, so it can be printed (``--plan``), cached,
diffed between runs, or handed to a browser agent / union API client as a
work list. Nothing here touches the network.

Two-stage recall
----------------
Real runs cannot afford every platform at once. ``build_plan`` therefore splits
the requested platforms into

* **stage 1** — the priority platforms (``priority: 1`` in
  ``config/platforms.yaml``, or whatever the caller passes as ``first``);
* **stage 2** — everything else.

Stage 1 is planned first and eats the budget first, so all of its tier 1 / 2 / 3
work survives; stage 2 only gets what is left. ``first_budget`` can cap stage 1
explicitly, which guarantees a slice for stage 2.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .keywords import Query, expand_queries, load_keywords, resolve_category
from .taxonomy import CategoryTask, build_category_tasks, load_platforms

DEFAULT_PLATFORMS = ("jd", "taobao")


def priority_platforms(config: dict[str, Any], priority: int = 1) -> list[str]:
    """Platform keys whose ``priority`` equals ``priority``, in config order."""
    return [
        key
        for key, entry in config.items()
        if isinstance(entry, dict) and int(entry.get("priority", 2)) == priority
    ]


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def split_stages(
    platforms: Iterable[str],
    config: dict[str, Any],
    first: Iterable[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Return ``(stage1, stage2)`` for the requested platforms.

    ``first=None`` means "use the config priority"; an explicit list (even an
    empty one) overrides it.
    """
    requested = _unique(platforms)
    if first is None:
        first = priority_platforms(config, 1)
    first_set = set(_unique(first))
    stage1 = [p for p in requested if p in first_set]
    stage2 = [p for p in requested if p not in first_set]
    return stage1, stage2


@dataclass
class RecallPlan:
    intent: str
    preset: str | None
    mode: str | None
    queries: list[Query] = field(default_factory=list)
    categories: list[CategoryTask] = field(default_factory=list)
    budget: int = 200
    planned_requests: int = 0
    dropped: list[dict[str, Any]] = field(default_factory=list)
    stage1_platforms: list[str] = field(default_factory=list)
    stage2_platforms: list[str] = field(default_factory=list)
    first_budget: int | None = None

    @property
    def requests(self) -> int:
        return len(self.queries) + sum(task.requests for task in self.categories)

    @property
    def _stage1_set(self) -> set[str]:
        return set(self.stage1_platforms)

    def _stage_of(self, platform: str) -> int:
        return 1 if platform in self._stage1_set else 2

    def as_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "preset": self.preset,
            "mode": self.mode,
            "budget": self.budget,
            "planned_requests": self.planned_requests,
            "requests": self.requests,
            "stages": [
                {
                    "stage": 1,
                    "platforms": self.stage1_platforms,
                    "budget": self.first_budget,
                },
                {
                    "stage": 2,
                    "platforms": self.stage2_platforms,
                    "budget": None
                    if self.first_budget is None
                    else max(self.budget - self.first_budget, 0),
                },
            ],
            "queries": [query.as_dict() for query in self.queries],
            "categories": [task.as_dict() for task in self.categories],
            "dropped": self.dropped,
        }

    def summary(self) -> dict[str, Any]:
        tiers: dict[int, int] = {}
        stage_requests: dict[int, int] = {1: 0, 2: 0}
        per_platform: dict[str, int] = {}
        for query in self.queries:
            tiers[query.tier] = tiers.get(query.tier, 0) + 1
            stage_requests[self._stage_of(query.platform)] += 1
            per_platform[query.platform] = per_platform.get(query.platform, 0) + 1
        for task in self.categories:
            tiers[task.tier] = tiers.get(task.tier, 0) + task.requests
            stage_requests[self._stage_of(task.platform)] += task.requests
            per_platform[task.platform] = per_platform.get(task.platform, 0) + task.requests
        return {
            "intent": self.intent,
            "preset": self.preset,
            "requests": self.requests,
            "budget": self.budget,
            "by_tier": {f"tier{tier}": count for tier, count in sorted(tiers.items())},
            "by_stage": {
                f"stage{stage}": count for stage, count in sorted(stage_requests.items())
            },
            "by_platform": {key: per_platform[key] for key in sorted(per_platform)},
            "dropped": len(self.dropped),
            "stage1_platforms": self.stage1_platforms,
            "stage2_platforms": self.stage2_platforms,
            "platforms": sorted({query.platform for query in self.queries}),
        }


def build_plan(
    intent: str,
    preset: str | None = None,
    mode: str | None = None,
    platforms: Iterable[str] = DEFAULT_PLATFORMS,
    budget: int = 200,
    keyword_config: dict[str, Any] | None = None,
    platform_config: dict[str, Any] | None = None,
    first: Iterable[str] | None = None,
    first_budget: int | None = None,
) -> RecallPlan:
    """Build an ordered, two-stage plan and cut it to ``budget`` requests.

    Ordering is strict: stage before tier, tier before phase (keyword queries
    come before category traversal), and inside one (stage, tier) the platforms
    are served round-robin. Stage 1 therefore always finishes before stage 2
    starts, tier 3 is what a budget cut removes first, and a tight budget
    spreads across platforms instead of starving the last one.
    """
    kw = keyword_config if keyword_config is not None else load_keywords()
    pc = platform_config if platform_config is not None else load_platforms()
    platforms = _unique(platforms)
    stage1, stage2 = split_stages(platforms, pc, first)
    stage_index = {platform: 0 for platform in stage1}
    for platform in stage2:
        stage_index[platform] = 1

    resolved = resolve_category(intent, kw)
    category_name = resolved[0] if resolved else None

    queries = expand_queries(intent, kw, platforms, preset)
    categories = build_category_tasks(platforms, pc, category_name)

    work: list[tuple[int, int, int, str, Any, int]] = []
    for stage, stage_platforms in ((0, stage1), (1, stage2)):
        for tier in (1, 2, 3):
            per_platform: dict[str, list[tuple[str, Any, int]]] = {
                platform: [] for platform in stage_platforms
            }
            for query in queries:
                if stage_index[query.platform] == stage and query.tier == tier:
                    per_platform[query.platform].append(("query", query, 1))
            for task in categories:
                if stage_index[task.platform] == stage and task.tier == tier:
                    per_platform[task.platform].append(("category", task, task.requests))
            depth = max((len(items) for items in per_platform.values()), default=0)
            # Round-robin across the stage's platforms: every platform gets its
            # first query of a tier before any platform gets its second, so a
            # tight budget starves nobody instead of starving the last platform.
            for rank in range(depth):
                for platform in stage_platforms:
                    items = per_platform[platform]
                    if rank < len(items):
                        kind, payload, cost = items[rank]
                        phase = 0 if kind == "query" else 1
                        work.append((stage, tier, phase, kind, payload, cost))

    plan = RecallPlan(
        intent=intent,
        preset=preset,
        mode=mode,
        budget=budget,
        stage1_platforms=stage1,
        stage2_platforms=stage2,
        first_budget=first_budget,
    )
    planned = 0
    stage1_spent = 0
    for stage, tier, _phase, kind, payload, cost in work:
        planned += cost
        if stage == 0 and first_budget is not None and stage1_spent + cost > first_budget:
            plan.dropped.append(
                {
                    "kind": kind,
                    "tier": tier,
                    "stage": 1,
                    "cost": cost,
                    "item": payload.as_dict(),
                    "reason": "stage 1 budget cap",
                }
            )
            continue
        if plan.requests + cost > budget:
            plan.dropped.append(
                {
                    "kind": kind,
                    "tier": tier,
                    "stage": stage + 1,
                    "cost": cost,
                    "item": payload.as_dict(),
                    "reason": "budget exceeded",
                }
            )
            continue
        if kind == "query":
            plan.queries.append(payload)
        else:
            plan.categories.append(payload)
        if stage == 0:
            stage1_spent += cost
    plan.planned_requests = planned
    return plan
