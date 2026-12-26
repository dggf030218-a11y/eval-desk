import pkgutil
from collections.abc import Callable
from importlib import import_module
from threading import RLock
from typing import TypeVar

from . import plugins
from .base import BaseEvaluator

T = TypeVar("T", bound=BaseEvaluator)
_registry: dict[str, type[BaseEvaluator]] = {}
_lock = RLock()


def register_evaluator(name: str) -> Callable[[type[T]], type[T]]:
    def register(cls: type[T]) -> type[T]:
        with _lock:
            if (
                not name.strip()
                or name in _registry
                or not issubclass(cls, BaseEvaluator)
            ):
                raise ValueError(f"注册失败或名称重复 {name}")
            _registry[name] = cls
        return cls

    return register


def list_scenarios() -> list[str]:
    with _lock:
        for mod in pkgutil.iter_modules(plugins.__path__, plugins.__name__ + "."):
            import_module(mod.name)
        return sorted(_registry)


def get_evaluator(name: str) -> BaseEvaluator:
    if name not in list_scenarios():
        raise ValueError(f"未知场景 {name}")
    return _registry[name]()
