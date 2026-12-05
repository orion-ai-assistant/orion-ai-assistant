from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


@dataclass(frozen=True)
class ToolContext:
    user_id: str
    chat_id: str
    turn_id: str
    cancelled: Callable[[], Awaitable[bool]]
    emit_answer: Callable[[str], Awaitable[None]] | None = None


@dataclass(frozen=True)
class Tool:
    id: str
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Callable[[Any, ToolContext], Awaitable[Any]]
    timeout_seconds: float = 30
    requires_browser: bool = False
    # On in a selection that never mentions it (one saved before the tool existed) while its group is on; a user
    # who unchecked it has it saved as false. Only for tools that touch nothing but what the user chose to keep.
    default_on: bool = False

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.id, "description": self.description,
            "parameters": portable_schema(inline_refs(self.input_model.model_json_schema())),
        }}


def inline_refs(schema: dict) -> dict:
    """A JSON schema with its `$defs` written in place of each `$ref` (a nested input model): some providers'
    function-calling schemas take no references."""
    defs = schema.get("$defs") or {}
    if not defs:
        return schema

    def walk(node):
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                rest = {k: v for k, v in node.items() if k != "$ref"}
                return {**walk(defs[ref.split("/")[-1]]), **walk(rest)}
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node
    return walk(schema)


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    description: str
    tools: tuple[Tool, ...]
    requires_browser: bool = False


def portable_schema(node):
    """A function-calling schema every provider takes (Gemini through the Router in particular): no `title`, no
    `default: null`, and an optional value (`anyOf` with `null`, what pydantic writes for `X | None`) is just `X`.
    An omitted argument is still accepted by the input model; only the model is no longer offered `null`."""
    if isinstance(node, list):
        return [portable_schema(v) for v in node]
    if not isinstance(node, dict):
        return node
    options = node.get("anyOf")
    if isinstance(options, list) and any(isinstance(o, dict) and o.get("type") == "null" for o in options):
        rest = [o for o in options if not (isinstance(o, dict) and o.get("type") == "null")]
        node = {k: v for k, v in node.items() if k != "anyOf"}
        if len(rest) == 1 and isinstance(rest[0], dict):
            node = {**rest[0], **node}
        elif rest:
            node["anyOf"] = rest
    out = {}
    for key, value in node.items():
        if key == "default" and value is None:
            continue
        if key == "properties" and isinstance(value, dict):  # Property NAMES (e.g. "title") are kept.
            out[key] = {name: portable_schema(prop) for name, prop in value.items()}
        elif key == "title" and isinstance(value, str):
            continue
        else:
            out[key] = portable_schema(value)
    return out
