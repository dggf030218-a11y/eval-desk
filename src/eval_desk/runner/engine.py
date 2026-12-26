import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import yaml
from openai import OpenAIError

from ..evaluators.base import BaseEvaluator, Case, result
from ..evaluators.llm_judge import Grade, LLMJudge, MockJudgeClient
from ..evaluators.registry import get_evaluator
from ..storage.db import Row, Store
from .clients import MockLLMClient, Pricing, Prompt, RemoteClient, Response, encode

log = logging.getLogger(__name__)


def load_cases(path: Path, plugin: BaseEvaluator) -> list[Case]:
    cases: dict[str, Case] = {}
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            c = Case.model_validate_json(line)
            plugin.validate_case(c)
            if c.case_id in cases:
                raise ValueError("重复 case_id")
            cases[c.case_id] = c
        except ValueError as exc:
            raise ValueError(f"{path} 第 {n} 行 {exc}") from exc
    if not cases:
        raise ValueError("数据集为空")
    return list(cases.values())


def parse(raw: str) -> Any:
    value = json.loads(raw)
    encode(value).encode("utf-8")
    return value


class EvalRunner:
    def __init__(self, store: Store, concurrency: int = 6) -> None:
        if concurrency < 1:
            raise ValueError("并发数必须为正")
        self.store = store
        self.concurrency = concurrency

    async def run_ab(
        self,
        scenario: str,
        prompt_a: Path,
        prompt_b: Path,
        dataset: Path,
        mock: bool = False,
        judge: bool = False,
    ) -> int:
        config, rows = await self.evaluate_ab(
            scenario, prompt_a, prompt_b, dataset, mock, judge
        )
        rid = self.store.save(scenario, config, rows)
        log.info("scenario=%s run_id=%d results=%d", scenario, rid, len(rows))
        return rid

    async def evaluate_ab(
        self,
        scenario: str,
        prompt_a: Path,
        prompt_b: Path,
        dataset: Path,
        mock: bool = False,
        judge: bool = False,
    ) -> tuple[Row, list[Row]]:
        """Evaluate a prompt pair without writing to the database."""
        plugin = get_evaluator(scenario)
        prompts = {
            arm: Prompt.model_validate(
                yaml.safe_load(path.read_text(encoding="utf-8-sig"))
            )
            for arm, path in zip("AB", [prompt_a, prompt_b])
        }
        for p in prompts.values():
            if p.scenario != scenario or "{input}" not in p.user:
                raise ValueError("Prompt 场景不匹配或缺少 {input}")
        cases = load_cases(dataset, plugin)
        pricing = Pricing(
            input_rate=0 if mock else float(os.getenv("INPUT_USD_PER_MILLION") or 0),
            output_rate=0 if mock else float(os.getenv("OUTPUT_USD_PER_MILLION") or 0),
        )
        client = MockLLMClient() if mock else RemoteClient()
        soft = (
            LLMJudge(client) if isinstance(client, RemoteClient) else MockJudgeClient()
        )
        sem = asyncio.Semaphore(self.concurrency)

        async def run_one(arm: str, p: Prompt, i: int, c: Case) -> Row:
            async with sem:
                start = time.perf_counter()
                parsed = None
                extra: Row = {}
                try:
                    response = await client.generate(
                        p, p.user.replace("{input}", encode(c.input)), plugin, c, i
                    )
                except Exception as exc:
                    if mock:
                        raise
                    log.warning(
                        "case=%s arm=%s request_error=%s",
                        c.case_id,
                        arm,
                        type(exc).__name__,
                    )
                    response = Response(
                        "", (time.perf_counter() - start) * 1000, 0, 0, True
                    )
                    ev = result(
                        {"schema_valid": 0.0},
                        {"request_error": type(exc).__name__},
                        response.latency_ms,
                    )
                else:
                    try:
                        parsed = parse(response.raw)
                    except (ValueError, RecursionError):
                        ev = result(
                            {"schema_valid": 0.0},
                            {"invalid_json": "返回内容不是合法 JSON"},
                            response.latency_ms,
                        )
                    else:
                        ev = plugin.evaluate(c, parsed, response.latency_ms)
                cost = pricing.cost(response)
                if judge and response.raw:
                    try:
                        jr = await soft.grade(c, response.raw)
                        cost += pricing.cost(jr)
                        extra = vars(jr)
                        grade = Grade.model_validate_json(jr.raw)
                        extra.update(grade.model_dump())
                        ev.metrics["professionalism"] = float(grade.score)
                    except (
                        OpenAIError,
                        ValueError,
                        OSError,
                        IndexError,
                        AttributeError,
                        TypeError,
                    ) as exc:
                        log.warning(
                            "case=%s judge_error=%s", c.case_id, type(exc).__name__
                        )
                        extra["error"] = type(exc).__name__
                return dict(
                    case_id=c.case_id,
                    arm=arm,
                    sample=c.model_dump(),
                    raw_output=response.raw,
                    parsed=parsed,
                    latency_ms=response.latency_ms,
                    input_tokens=response.input_tokens,
                    output_tokens=response.output_tokens,
                    cost_usd=cost,
                    estimated=response.estimated,
                    judge=extra,
                    **ev.model_dump(),
                )

        try:
            rows = await asyncio.gather(
                *(
                    run_one(arm, p, i, c)
                    for i, c in enumerate(cases)
                    for arm, p in prompts.items()
                )
            )
        finally:
            if isinstance(client, RemoteClient):
                await client.api.close()
        config = {
            "model": client.model,
            "mock": mock,
            "judge": judge,
            "pricing": pricing.model_dump(),
            "prompts": {k: p.model_dump() for k, p in prompts.items()},
        }
        return config, rows
