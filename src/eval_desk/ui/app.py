import asyncio
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from eval_desk.report import display, labels, markdown, summarize
from eval_desk.runner.engine import EvalRunner
from eval_desk.storage.db import Row, Store


def ensure_demo(store: Store) -> None:
    scenario = "interview_431"
    root = Path(__file__).resolve().parents[3]
    prompts = root / "prompts" / scenario

    def generate() -> tuple[Row, list[Row]]:
        return asyncio.run(
            EvalRunner(store).evaluate_ab(
                scenario,
                prompts / "v1_baseline.yaml",
                prompts / "v2_strict_rubric.yaml",
                root / "datasets" / "sufe431_golden.jsonl",
                mock=True,
            )
        )

    store.ensure_run(scenario, generate)


def dashboard(run: Row, rows: list[Row]) -> None:
    cfg = run["config"]
    names = labels(run["scenario"])
    stats = summarize(rows)
    keys = [
        k
        for k in dict.fromkeys([*names, *stats["A"], *stats["B"]])
        if any(k in v for v in stats.values())
    ]
    st.title("Prompt A/B 评测工作台")
    st.caption(
        f"#{run['run_id']}  ·  {run['created_at']} UTC  ·  {cfg['model']}  ·  {len(rows) // 2} 组样本"
    )
    if cfg["mock"]:
        st.info("离线模拟使用黄金标注，结果仅供验证流程。")
    st.download_button(
        label="导出当前实验 Markdown 报告",
        data=markdown(run, rows),
        file_name=f"eval_report_run_{run['run_id']}.md",
        mime="text/markdown; charset=utf-8",
        type="primary",
    )
    for arm, data in stats.items():
        st.subheader(f"{arm}　{cfg['prompts'][arm]['version']}")
        for i in range(0, len(keys), 4):
            for col, k in zip(st.columns(4), keys[i : i + 4]):
                col.metric(
                    names.get(k, k), display(k, data[k][0]) if k in data else "—"
                )
    with st.expander("查看实验配置和 Prompt"):
        st.json(cfg)
    chart_keys = st.multiselect(
        "对比指标", keys, default=keys[:4], format_func=lambda k: names.get(k, k)
    )
    if chart_keys:
        fig = make_subplots(
            rows=(len(chart_keys) + 1) // 2,
            cols=2,
            subplot_titles=[names.get(k, k) for k in chart_keys],
        )
        for i, k in enumerate(chart_keys):
            for arm, color in zip("AB", ["#5267B8", "#078477"]):
                if k in stats[arm]:
                    value, n = stats[arm][k]
                    fig.add_trace(
                        go.Bar(
                            x=[arm],
                            y=[value],
                            text=[display(k, value)],
                            textposition="auto",
                            marker_color=color,
                            hovertemplate=f"{arm} · n={n} · %{{y:.4f}}<extra></extra>",
                        ),
                        row=i // 2 + 1,
                        col=i % 2 + 1,
                    )
        fig.update_layout(
            showlegend=False,
            height=265 * ((len(chart_keys) + 1) // 2),
            margin={"t": 40, "b": 25},
        )
        st.plotly_chart(fig, use_container_width=True)
    st.caption("各图纵轴独立。悬停查看有效样本数，结构错误计入规则失败。")


def diagnose(store: Store, rid: int, rows: list[Row]) -> None:
    st.header("Bad Case 诊断台")
    tags = sorted({t for r in rows for t in r["bad_case_tags"]})
    selected = st.multiselect("错误标签（匹配任一）", tags, key=f"tags-{rid}")
    show_all = st.checkbox("包括全部通过的样本")
    ids = sorted(
        {
            r["case_id"]
            for r in rows
            if (
                set(selected).intersection(r["bad_case_tags"])
                if selected
                else show_all or not r["passed"]
            )
        }
    )
    if not ids:
        st.success("没有符合条件的失败样本")
        return
    cid = st.selectbox("样本", ids, key=f"case-{rid}")
    pair = [r for r in rows if r["case_id"] == cid]
    sample = pair[0]["sample"]
    st.caption(f"{sample['category']} · {sample['edge_case_tag']}")
    st.json(sample["input"])
    for col, r in zip(st.columns(2), pair):
        with col:
            arm = r["arm"]
            st.subheader(f"Prompt {arm}")
            (st.success if r["passed"] else st.error)(r["details"])
            st.write("标准答案")
            st.json(sample["ground_truth"])
            st.write("完整输出")
            st.code(r["raw_output"], language="json")
            with st.expander("指标与裁判"):
                st.json(
                    {
                        k: r[k]
                        for k in (
                            "metrics",
                            "parsed",
                            "bad_case_tags",
                            "judge",
                            "latency_ms",
                            "input_tokens",
                            "output_tokens",
                            "estimated",
                            "cost_usd",
                        )
                    }
                )
            with st.form(f"note-{rid}-{cid}-{arm}"):
                note = st.text_area(
                    f"{arm} 人工备注", r["note"], key=f"text-{rid}-{cid}-{arm}"
                )
                if st.form_submit_button(f"保存 {arm} 备注"):
                    store.annotate(rid, cid, arm, note)
                    st.rerun()


def main() -> None:
    st.set_page_config(page_title="Eval Desk", layout="wide")
    store = Store()
    ensure_demo(store)
    runs = store.runs()
    st.sidebar.title("Eval Desk")
    if not runs:
        st.info("暂无实验，请先运行 eval-desk run-ab。")
        return
    scenario = st.sidebar.selectbox(
        "Scenario（场景）", sorted({r["scenario"] for r in runs})
    )
    rid = st.sidebar.selectbox(
        "历史实验 Run ID", [r["run_id"] for r in runs if r["scenario"] == scenario]
    )
    run, rows = store.read(rid)
    dashboard(run, rows)
    diagnose(store, rid, rows)


if __name__ == "__main__":
    main()
