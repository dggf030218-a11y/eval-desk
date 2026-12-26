import asyncio
import json
import os
import time
from dataclasses import dataclass
from typing import Literal

from openai import AsyncOpenAI
from pydantic import Field

from ..evaluators.base import BaseEvaluator, Case, Strict, Text


class Prompt(Strict):
    scenario: Text
    version: Text
    variant: Literal["baseline", "strict"] = "baseline"
    system: Text
    user: Text


@dataclass
class Response:
    raw: str
    latency_ms: float
    input_tokens: int
    output_tokens: int
    estimated: bool = False


def estimate(s: str) -> int:
    return (len(s.encode()) + 2) // 3


class MockLLMClient:
    model = "mock"

    async def generate(
        self, p: Prompt, user: str, plugin: BaseEvaluator, case: Case, index: int
    ) -> Response:
        await asyncio.sleep(0)
        raw = plugin.mock(case, p.variant, index)
        return Response(
            raw, 420 + index * 57 % 800, estimate(p.system + user), estimate(raw), True
        )


class RemoteClient:
    def __init__(self) -> None:
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            raise ValueError("缺少 OPENAI_API_KEY，请配置 .env 或使用 --mock")
        self.model = os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
        self.api = AsyncOpenAI(
            api_key=key,
            base_url=os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1",
            timeout=45,
            max_retries=2,
        )

    async def request(self, system: str, user: str) -> Response:
        start = time.perf_counter()
        res = await self.api.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        ms = (time.perf_counter() - start) * 1000
        raw = res.choices[0].message.content or ""
        u = res.usage
        return Response(
            raw,
            ms,
            u.prompt_tokens if u else estimate(system + user),
            u.completion_tokens if u else estimate(raw),
            u is None,
        )

    async def generate(
        self, p: Prompt, user: str, plugin: BaseEvaluator, case: Case, index: int
    ) -> Response:
        return await self.request(p.system, user)


class Pricing(Strict):
    input_rate: float = Field(ge=0)
    output_rate: float = Field(ge=0)

    def cost(self, response: Response) -> float:
        return (
            response.input_tokens * self.input_rate
            + response.output_tokens * self.output_rate
        ) / 1e6


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)
