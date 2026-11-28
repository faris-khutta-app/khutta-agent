"""Tool registry. Add a tool by decorating a function with @tool(...).

mode="read"    : exploration tool, runs without approval, must not change anything.
mode="execute" : changes the outside world, runs ONLY after the user presses
                 «موافق، نفّذ» (enforced in agent.py, not here).
"""
from dataclasses import dataclass
from typing import Callable

REGISTRY: dict[str, "Tool"] = {}


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON schema
    mode: str
    func: Callable[[dict], dict]

    def schema(self) -> dict:
        """OpenAI / Ollama function-calling schema."""
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}


def tool(name: str, description: str, parameters: dict, mode: str = "read"):
    assert mode in ("read", "execute")

    def deco(fn):
        REGISTRY[name] = Tool(name, description, parameters, mode, fn)
        return fn
    return deco


def get(name: str) -> Tool:
    if name not in REGISTRY:
        raise KeyError(name)
    return REGISTRY[name]


def schemas(mode: str | None = None) -> list[dict]:
    return [t.schema() for t in REGISTRY.values() if mode is None or t.mode == mode]
