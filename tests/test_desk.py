import asyncio
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from eval_desk.cli import app
from eval_desk.evaluators import plugins
from eval_desk.evaluators.registry import get_evaluator, list_scenarios
from eval_desk.report import markdown, summarize
from eval_desk.runner.clients import RemoteClient, Response
from eval_desk.runner.engine import EvalRunner, load_cases, parse
from eval_desk.storage.db import Store

FIN = "interview_431"
PROMPTS = Path("prompts") / FIN
A = PROMPTS / "v1_baseline.yaml"
B = PROMPTS / "v2_strict_rubric.yaml"
DATASET = Path("datasets/sufe431_golden.jsonl")


def test_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert FIN in list_scenarios()
    with pytest.raises(ValueError):
        get_evaluator("unknown")
    (tmp_path / "new_plugin.py").write_text(
        """
from eval_desk.evaluators.registry import register_evaluator
from eval_desk.evaluators.plugins.interview_431 import Interview
@register_evaluator('third')
class Third(Interview):pass
""",
        encoding="utf8",
    )
    monkeypatch.setattr(plugins, "__path__", [*plugins.__path__, str(tmp_path)])
    assert type(get_evaluator("third")).__name__ == "Third"


@pytest.mark.parametrize(
    "score,hit", [(84, True), (94, True), (83, False), (95, False)]
)
def test_score(score: int, hit: bool) -> None:
    plugin = get_evaluator(FIN)
    c = load_cases(DATASET, plugin)[0]
    data = {
        "score": score,
        "strengths": [],
        "weaknesses": [],
        "follow_up_question": "新项目的资本结构如何估计？",
    }
    ev = plugin.evaluate(c, data, 3000)
    assert ev.passed is hit and ev.metrics["mae"] == abs(score - 89)
    assert ev.metrics["within_tolerance"] == hit
    assert ("score_drift" in ev.bad_case_tags) != hit
    data.update(follow_up_question=c.input["question"] + "！")
    assert {"high_latency", "repeated_question"} <= set(
        plugin.evaluate(c, data, 3001).bad_case_tags
    )
    data.update(score="90")
    assert "schema_error" in plugin.evaluate(c, data, 1).bad_case_tags


def test_pipeline(tmp_path: Path) -> None:
    db = Store(tmp_path / "runs.db")
    rid = asyncio.run(
        EvalRunner(db, 2).run_ab(FIN, A, B, DATASET, mock=True, judge=True)
    )
    run, rows = db.read(rid)
    assert len(rows) == 24 and run["scenario"] == FIN
    s = summarize(rows)
    assert s["A"]["pass_rate"] == (10 / 12, 12)
    assert s["B"]["pass_rate"] == (1, 12)
    assert s["A"]["within_tolerance"] == (10 / 11, 11)
    assert s["B"]["within_tolerance"] == (1, 12)
    assert s["B"]["mae"][0] < s["A"]["mae"][0]
    assert s["B"]["professionalism"][0] > 0
    assert all(
        r["raw_output"] and r["input_tokens"] and not r["cost_usd"] for r in rows
    )
    assert "invalid_json" in markdown(run, rows)
    db.annotate(rid, rows[0]["case_id"], "A", "复核")
    assert db.read(rid)[1][0]["note"] == "复核"
    assert db.read(rid)[1][1]["note"] == ""
    with pytest.raises(sqlite3.IntegrityError):
        db.save(FIN, {}, rows + rows)
    assert len(db.runs()) == 1


def test_mismatch(tmp_path: Path) -> None:
    db = Store(tmp_path / "runs.db")
    other = tmp_path / "other.yaml"
    other.write_text(
        B.read_text(encoding="utf8").replace(FIN, "other"), encoding="utf8"
    )
    with pytest.raises(ValueError, match="场景不匹配"):
        asyncio.run(EvalRunner(db).run_ab(FIN, A, other, DATASET, mock=True))
    assert not db.runs()


def test_ui_and_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    import streamlit as st
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("EVAL_DB", str(tmp_path / "ui.db"))
    download = Mock(wraps=st.download_button)
    monkeypatch.setattr(st, "download_button", download)
    runner = CliRunner()
    for flags in ([], ["--judge"]):
        res = runner.invoke(
            app,
            [
                "run-ab",
                "--scenario",
                FIN,
                "--prompt-a",
                str(A),
                "--prompt-b",
                str(B),
                "--dataset",
                str(DATASET),
                "--mock",
                *flags,
            ],
        )
        assert res.exit_code == 0, res.output
    report = tmp_path / "report.md"
    assert (
        runner.invoke(
            app, ["export-report", "--run-id", "2", "--output", str(report)]
        ).exit_code
        == 0
    )
    assert "score_drift" in report.read_text(encoding="utf8")
    at = AppTest.from_file(
        str(Path("streamlit_app.py").resolve()), default_timeout=30
    ).run()
    assert not at.exception
    assert download.call_args.kwargs["label"] == "导出当前实验 Markdown 报告"
    assert download.call_args.kwargs["file_name"] == "eval_report_run_2.md"
    assert download.call_args.kwargs["data"] == report.read_text(encoding="utf8")
    assert at.sidebar.selectbox[0].options == [FIN]
    assert {"MAE · 分", "区间命中率", "专业度"} <= {m.label for m in at.metric}
    at.multiselect[1].select("score_drift").run()
    at.text_area[0].input("人工确认")
    at.button[0].click().run()
    assert any(r["note"] == "人工确认" for r in Store().read(2)[1])
    assert "人工确认" in download.call_args.kwargs["data"]
    assert "F107" in download.call_args.kwargs["data"]
    at.sidebar.selectbox[1].select(1).run()
    assert download.call_args.kwargs["file_name"] == "eval_report_run_1.md"
    assert download.call_args.kwargs["data"] == markdown(*Store().read(1))
    assert "专业度" not in [m.label for m in at.metric]
    assert at.text_area[0].value == ""
    assert not at.exception and "MAE · 分" in [m.label for m in at.metric]


@pytest.mark.parametrize("raw", ["Infinity", '{"score": NaN}', "not JSON"])
def test_non_json(raw: str) -> None:
    with pytest.raises(ValueError):
        parse(raw)


def test_duplicate_case(tmp_path: Path) -> None:
    line = DATASET.read_text(encoding="utf8").splitlines()[0]
    path = tmp_path / "dup.jsonl"
    path.write_text(line + "\n" + line, encoding="utf8")
    with pytest.raises(ValueError, match="重复"):
        load_cases(path, get_evaluator(FIN))


def test_remote_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import secrets

    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    monkeypatch.setenv("INPUT_USD_PER_MILLION", "2")
    monkeypatch.setenv("OUTPUT_USD_PER_MILLION", "5")
    active = peak = 0

    async def stub(self: RemoteClient, system: str, user: str) -> Response:
        nonlocal active, peak
        assert "ground_truth" not in user and "expected_score_min" not in user
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        if "WACC" in user:
            raise TimeoutError
        if "专业性" in system:
            return Response("bad judge", 1, 10, 2)
        return Response(
            '{"score":75,"strengths":[],"weaknesses":[],"follow_up_question":"举例说明?"}',
            12,
            20,
            5,
        )

    monkeypatch.setattr(RemoteClient, "request", stub)
    db = Store(tmp_path / "remote.db")
    rid = asyncio.run(EvalRunner(db, 3).run_ab(FIN, A, B, DATASET, judge=True))
    _, rows = db.read(rid)
    assert peak == 3 and len(rows) == 24
    assert sum("request_error" in r["bad_case_tags"] for r in rows) == 2
    assert rows[-1]["cost_usd"] == pytest.approx(95 / 1e6)
    assert "error" in rows[-1]["judge"] and "professionalism" not in rows[-1]["metrics"]


def test_numeric_json_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from eval_desk.evaluators.base import Case
    from eval_desk.evaluators.plugins.interview_431 import Interview

    def scalar(self: Interview, case: Case, variant: str, index: int) -> str:
        return "42"

    monkeypatch.setattr(Interview, "mock", scalar)
    db = Store(tmp_path / "scalar.db")
    rid = asyncio.run(EvalRunner(db).run_ab(FIN, A, B, DATASET, mock=True))
    _, rows = db.read(rid)
    assert all(r["parsed"] == 42 and "schema_error" in r["bad_case_tags"] for r in rows)
    assert "mae" not in summarize(rows)["A"]


def test_missing_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    db = Store(tmp_path / "dry.db")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        asyncio.run(EvalRunner(db).run_ab(FIN, A, B, DATASET))
    assert not db.runs()


def test_duplicate_registration() -> None:
    from eval_desk.evaluators.registry import register_evaluator

    with pytest.raises(ValueError, match="名称重复"):
        register_evaluator(FIN)(type(get_evaluator(FIN)))


def test_cloud_cold_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from streamlit.testing.v1 import AppTest

    entry = Path("streamlit_app.py").resolve()
    path = tmp_path / "cloud.sqlite3"
    monkeypatch.setenv("EVAL_DB", str(path))
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.chdir(tmp_path)
    app_test = AppTest.from_file(str(entry), default_timeout=30).run()
    assert not app_test.exception
    assert app_test.get("plotly_chart") and len(app_test.code) == 2
    assert "score_drift" in app_test.multiselect[1].options
    db = Store(path)
    run, rows = db.read(1)
    assert run["scenario"] == FIN and run["config"]["mock"]
    assert len(rows) == 24
    db.annotate(1, "F102", "A", "保留")
    app_test.run()
    assert not app_test.exception and len(db.runs()) == 1
    assert any(row["note"] == "保留" for row in db.read(1)[1])


@pytest.mark.parametrize("other_history", [False, True])
def test_concurrent_demo(tmp_path: Path, other_history: bool) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from eval_desk.ui.app import ensure_demo

    path = tmp_path / "shared.sqlite3"
    if other_history:
        Store(path).save("another", {}, [])

    def visit(database: Path) -> None:
        ensure_demo(Store(database))

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(visit, [path] * 6))
    db = Store(path)
    expected = [FIN, "another"] if other_history else [FIN]
    assert [r["scenario"] for r in db.runs()] == expected
    assert len(db.read(len(expected))[1]) == 24


def test_cloud_requirements() -> None:
    import tomllib

    dependencies = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf8"))[
        "project"
    ]["dependencies"]
    assert set(dependencies) <= set(
        Path("requirements.txt").read_text(encoding="utf8").splitlines()
    )
