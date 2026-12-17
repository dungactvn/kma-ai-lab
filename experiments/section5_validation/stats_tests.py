"""Paired exact McNemar test with Holm step-down correction for Section 5.2 LSR tables."""
from __future__ import annotations

import json
import math
from pathlib import Path


def mcnemar_exact_p(b: int, c: int) -> float:
    """Two-sided exact binomial test on discordant pairs (b, c) under p = 0.5."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2**n)
    return min(1.0, 2.0 * tail)


def holm_adjust(p_values: list[float]) -> list[float]:
    """Holm-Bonferroni step-down adjusted p-values preserving original order."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, idx in enumerate(order):
        factor = m - rank
        val = min(1.0, p_values[idx] * factor)
        running_max = max(running_max, val)
        adjusted[idx] = running_max
    return adjusted


def run_stats(data: dict) -> dict:
    out: dict = {}
    for scope in ("all", "sensitivity"):
        tables = data["lsr"][scope]
        methods = sorted(tables.keys())
        raw_p: list[float] = []
        items: list[dict] = []
        for m in methods:
            a00, b01, c10, d11 = tables[m]
            p_val = mcnemar_exact_p(b01, c10)
            raw_p.append(p_val)
            items.append(
                {
                    "method": m,
                    "n": a00 + b01 + c10 + d11,
                    "counts_00_01_10_11": [a00, b01, c10, d11],
                    "discordant_01_vs_10": [b01, c10],
                    "mcnemar_exact_p": p_val,
                }
            )
        adj_p = holm_adjust(raw_p)
        for item, p_adj in zip(items, adj_p):
            item["holm_adjusted_p"] = p_adj

        pooled = [sum(tables[m][i] for m in methods) for i in range(4)]
        out[scope] = {
            "pooled_00_01_10_11": pooled,
            "pooled_mcnemar_exact_p": mcnemar_exact_p(pooled[1], pooled[2]),
            "per_method": items,
        }
    return out


if __name__ == "__main__":
    agg_path = Path(__file__).with_name("aggregate.json")
    payload = json.loads(agg_path.read_text(encoding="utf-8"))
    report = run_stats(payload)
    print(json.dumps(report, ensure_ascii=False, indent=2))
