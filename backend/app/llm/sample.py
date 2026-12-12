"""按 JSON Schema 造一份示例数据，供模拟模型返回结构合法的结果。"""

from __future__ import annotations

from typing import Any

_MAX_DEPTH = 10


def sample_from_schema(schema: dict[str, Any], root: dict[str, Any] | None = None) -> Any:
    return _sample(schema, root or schema, 0)


def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise ValueError(f"不支持的引用：{ref}")
        node: Any = root
        for part in ref[2:].split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        schema = node
    return schema


def _pick(options: list[dict[str, Any]], root: dict[str, Any]) -> dict[str, Any]:
    for option in options:
        if _resolve(option, root).get("type") != "null":
            return option
    return options[0]


def _sample(schema: dict[str, Any], root: dict[str, Any], depth: int) -> Any:
    if depth > _MAX_DEPTH:
        return None
    schema = _resolve(schema, root)
    for key in ("const", "enum"):
        if key in schema:
            value = schema[key]
            return value if key == "const" else value[0]
    if schema.get("examples"):
        return schema["examples"][0]
    if "default" in schema:
        return schema["default"]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return _sample(_pick(schema[key], root), root, depth + 1)
    if "allOf" in schema:
        return _sample(schema["allOf"][0], root, depth + 1)

    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((item for item in kind if item != "null"), kind[0])

    if kind == "string":
        if schema.get("format") in ("date-time",):
            return "2026-01-01T00:00:00Z"
        if schema.get("format") == "date":
            return "2026-01-01"
        if schema.get("format") == "uuid":
            return "00000000-0000-0000-0000-000000000000"
        return f"示例{schema.get('title') or '文本'}"
    if kind in ("integer", "number"):
        low, high = schema.get("minimum"), schema.get("maximum")
        value = low if low is not None else (1 if kind == "integer" else 0.5)
        if high is not None and value > high:
            value = high
        return int(value) if kind == "integer" else float(value)
    if kind == "boolean":
        return True
    if kind == "null":
        return None
    if kind == "array":
        count = min(max(1, schema.get("minItems", 1)), schema.get("maxItems", 1))
        return [_sample(schema.get("items", {}), root, depth + 1) for _ in range(count)]
    if kind == "object":
        return {
            name: _sample(prop, root, depth + 1)
            for name, prop in schema.get("properties", {}).items()
        }
    return None
