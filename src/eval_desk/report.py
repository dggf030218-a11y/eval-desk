from statistics import fmean

from .evaluators.registry import get_evaluator, list_scenarios
from .storage.db import Row


def labels(scenario: str) -> dict[str, str]:
    custom = get_evaluator(scenario).labels if scenario in list_scenarios() else {}
    return {
        "pass_rate": "规则通过率",
        **custom,
        "schema_valid": "结构有效率",
        "professionalism": "专业度",
        "latency_ms": "平均延迟 ms",
        "total_tokens": "总 Tokens",
        "cost_usd": "总成本 USD",
    }


def summarize(rows: list[Row]) -> dict[str, dict[str, tuple[float, int]]]:
    out: dict[str, dict[str, tuple[float, int]]] = {}
    for arm in "AB":
        group = [r for r in rows if r["arm"] == arm]
        n = len(group)
        values: dict[str, list[float]] = {}
        for r in group:
            for key, v in r["metrics"].items():
                values.setdefault(key, []).append(v)
        out[arm] = {
            "pass_rate": (fmean(r["passed"] for r in group), n),
            **{k: (fmean(v), len(v)) for k, v in values.items()},
            "latency_ms": (fmean(r["latency_ms"] for r in group), n),
            "total_tokens": (
                sum(
                    r[k] + r["judge"].get(k, 0)
                    for r in group
                    for k in ("input_tokens", "output_tokens")
                ),
                n,
            ),
            "cost_usd": (sum(r["cost_usd"] for r in group), n),
        }
    return out


def display(k: str, v: float) -> str:
    if k in {
        "pass_rate",
        "schema_valid",
        "within_tolerance",
    }:
        return f"{v:.2%}"
    if k == "cost_usd":
        return f"{v:.8f}"
    if k == "total_tokens":
        return str(int(v))
    return f"{v:.2f}"


def markdown(run: Row, rows: list[Row]) -> str:
    s = summarize(rows)
    names = labels(run["scenario"])
    cfg = run["config"]
    versions = [p["version"] for p in cfg["prompts"].values()]
    lines = [
        f"# {run['scenario']} · Run {run['run_id']}",
        f"{run['created_at']} UTC · {cfg['model']} · A {versions[0]} / B {versions[1]}",
        "Mock 使用标注模拟，耗时和 Tokens 为估计，费用为零。"
        if cfg["mock"]
        else "费用按配置单价估算，未配置则为零。缺少用量时估计 Tokens。",
        "括号为有效样本数。规则通过率含全部请求，业务指标仅统计可评分输出。",
        "| 指标 | A | B |\n|---|---:|---:|",
    ]
    for k in dict.fromkeys([*names, *s["A"], *s["B"]]):
        if not any(k in a for a in s.values()):
            continue
        cells = [
            f"{display(k, a[k][0])} ({a[k][1]})" if k in a else "—" for a in s.values()
        ]
        lines.append(f"| {names.get(k, k)} | {' | '.join(cells)} |")
    lines.append("\n## 失败与备注")
    for r in rows:
        if not r["passed"] or r["note"]:
            lines.append(
                f"- {r['case_id']} · {r['arm']} · {', '.join(r['bad_case_tags'])} · {r['details']} {r['note']}"
            )
    return "\n\n".join(lines[:4]) + "\n\n" + "\n".join(lines[4:]) + "\n"
