import json
import re
from difflib import SequenceMatcher
from typing import Any, ClassVar

from pydantic import Field, ValidationError

from ..base import BaseEvaluator, Case, EvalResult, Strict, Text, invalid, result
from ..registry import register_evaluator


class Answer(Strict):
    question: Text
    candidate_answer: Text


class Truth(Strict):
    reference_points: list[Text] = Field(min_length=1)
    expected_score_min: float = Field(ge=0, le=100)
    expected_score_max: float = Field(ge=0, le=100)


class Output(Strict):
    score: float = Field(ge=0, le=100)
    strengths: list[Text]
    weaknesses: list[Text]
    follow_up_question: Text


@register_evaluator("interview_431")
class Interview(BaseEvaluator):
    labels: ClassVar[dict[str, str]] = {
        "mae": "MAE · 分",
        "within_tolerance": "区间命中率",
        "similarity": "追问相似度",
    }

    def validate_case(self, case: Case) -> None:
        Answer.model_validate(case.input)
        truth = Truth.model_validate(case.ground_truth)
        if truth.expected_score_min > truth.expected_score_max:
            raise ValueError("分数区间倒置")

    def evaluate(self, case: Case, output: Any, latency_ms: float) -> EvalResult:
        try:
            out = Output.model_validate(output)
        except ValidationError as exc:
            return invalid(exc, latency_ms)
        t = Truth.model_validate(case.ground_truth)
        lo, hi = t.expected_score_min, t.expected_score_max

        def clean(s: str) -> str:
            return re.sub(r"\W+", "", s.casefold())

        q, f = clean(case.input["question"]), clean(out.follow_up_question)
        sim = SequenceMatcher(None, q, f, autojunk=False).ratio()
        errors: dict[str, str] = {}
        if not lo <= out.score <= hi:
            errors["score_drift"] = f"评分 {out.score:g} 超出 [{lo:g}, {hi:g}]"
        if not f or sim >= 0.85:
            errors["repeated_question"] = "追问无有效内容或与原题重复"
        return result(
            {
                "schema_valid": 1.0,
                "mae": abs(out.score - (lo + hi) / 2),
                "within_tolerance": float(lo <= out.score <= hi),
                "similarity": sim,
            },
            errors,
            latency_ms,
        )

    def mock(self, case: Case, variant: str, index: int) -> str:
        t = Truth.model_validate(case.ground_truth)
        if variant == "baseline" and index % 12 == 6:
            return '{"score": 78,'
        drift = variant == "baseline" and index % 12 == 1
        score = (t.expected_score_min + t.expected_score_max) / 2
        return json.dumps(
            {
                "score": min(100, score + 36)
                if drift
                else round(score) + index % 3 - 1
                if 1 <= score <= 99
                else score,
                "strengths": ["尝试回应核心问题"] if score >= 50 else [],
                "weaknesses": ["可进一步展开" + t.reference_points[-1]],
                "follow_up_question": case.input["question"]
                if drift
                else "能否结合具体案例说明" + t.reference_points[0] + "？",
            },
            ensure_ascii=False,
        )
