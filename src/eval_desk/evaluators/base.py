from abc import ABC, abstractmethod
from typing import Annotated, Any, ClassVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    ValidationError,
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Case(Strict):
    case_id: Text
    category: Text
    input: dict[str, Any]
    ground_truth: dict[str, Any]
    edge_case_tag: Text


class EvalResult(Strict):
    passed: bool
    metrics: dict[str, FiniteFloat]
    bad_case_tags: list[str] = Field(default_factory=list)
    details: str = ""


class BaseEvaluator(ABC):
    labels: ClassVar[dict[str, str]] = {}

    def validate_case(self, case: Case) -> None:
        """Override to validate domain inputs before calling the API."""

    @abstractmethod
    def evaluate(self, case: Case, output: Any, latency_ms: float) -> EvalResult: ...
    def mock(self, case: Case, variant: str, index: int) -> str:
        raise NotImplementedError("插件尚未提供离线模拟")


def result(
    metrics: dict[str, float], errors: dict[str, str], latency_ms: float
) -> EvalResult:
    if latency_ms > 3000:
        errors["high_latency"] = f"耗时 {latency_ms:.0f} ms 超过 3000 ms"
    return EvalResult(
        passed=not errors,
        metrics=metrics,
        bad_case_tags=list(errors),
        details="；".join(errors.values()) or "规则全部通过",
    )


def invalid(exc: ValidationError, latency_ms: float) -> EvalResult:
    return result(
        {"schema_valid": 0.0},
        {"schema_error": str(exc.errors(include_input=False, include_url=False))},
        latency_ms,
    )
