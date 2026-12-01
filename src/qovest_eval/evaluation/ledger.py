"""Local, typed dependency experiment; this does not modify a platform agent."""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Fact:
    value: float
    unit: str
    period: str
    source_id: str
    version: int


class FactLedger:
    def __init__(self):
        self.facts: dict[str, Fact] = {}
        self.derived: dict[str, tuple[tuple[str, ...], Callable]] = {}
        self.values: dict[str, float] = {}

    def add_derived(self, name: str, dependencies: tuple[str, ...], function: Callable) -> None:
        if name in dependencies or name in self.facts or name in self.derived:
            raise ValueError("重复或循环节点")
        if not all(d in self.facts or d in self.derived for d in dependencies):
            raise ValueError("依赖必须先注册，确保拓扑有序")
        self.derived[name] = (dependencies, function)
        self.values[name] = float(function(*(self.values[d] for d in dependencies)))

    def update(self, name: str, fact: Fact) -> list[str]:
        previous = self.facts.get(name)
        if name in self.derived:
            raise ValueError("计算节点不能写成输入")
        if previous and (
            fact.version <= previous.version
            or (fact.unit, fact.period) != (previous.unit, previous.period)
        ):
            raise ValueError("事实版本或口径冲突")
        self.facts[name] = fact
        self.values[name] = fact.value
        dirty = {name}
        recomputed = []
        for node, (dependencies, function) in self.derived.items():
            if dirty.intersection(dependencies):
                self.values[node] = float(function(*(self.values[d] for d in dependencies)))
                dirty.add(node)
                recomputed.append(node)
        return recomputed
