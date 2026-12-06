"""Minimal JSON Schema validator (draft 2020-12 subset, stdlib only).

Supported keywords: type, enum, const, required, properties,
additionalProperties, items, minItems, uniqueItems, minLength, pattern,
minimum, $ref (local "#/$defs/..."), allOf, if/then.
The bundled schemas use only these keywords; ``tests/unit/test_schema.py``
guards that assumption.  If ``jsonschema`` is installed it is not required.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .util import ASSETS_DIR, DocReviewError

SUPPORTED = {"$schema", "$id", "title", "description", "type", "enum", "const", "required", "properties",
             "additionalProperties", "items", "minItems", "uniqueItems", "minLength", "pattern", "minimum",
             "$ref", "$defs", "allOf", "if", "then", "examples", "default"}

_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
}


def _is_type(v: Any, t: str) -> bool:
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


def validate(instance: Any, schema: dict, root: dict | None = None, path: str = "$") -> list[str]:
    root = root or schema
    errors: list[str] = []
    for k in schema:
        if k not in SUPPORTED:
            raise DocReviewError(f"schema keyword not supported by bundled validator: {k}")
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            raise DocReviewError(f"unsupported $ref {ref}")
        errors += validate(instance, root["$defs"][ref.split("/")[-1]], root, path)
    if "allOf" in schema:
        for s in schema["allOf"]:
            errors += validate(instance, s, root, path)
    if "if" in schema:
        if not validate(instance, schema["if"], root, path):
            errors += validate(instance, schema.get("then", {}), root, path)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(instance, t) for t in types):
            return errors + [f"{path}: expected {'/'.join(types)}, got {type(instance).__name__}"]
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in {schema['enum']}")
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: must equal {schema['const']!r}")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: {instance!r} does not match {schema['pattern']}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool) and "minimum" in schema:
        if instance < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}: missing required property {req!r}")
        props = schema.get("properties", {})
        for k, v in instance.items():
            if k in props:
                errors += validate(v, props[k], root, f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property {k!r}")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors += validate(v, schema["additionalProperties"], root, f"{path}.{k}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if schema.get("uniqueItems"):
            seen = [json.dumps(x, sort_keys=True) for x in instance]
            if len(seen) != len(set(seen)):
                errors.append(f"{path}: items are not unique")
        if "items" in schema:
            for i, v in enumerate(instance):
                errors += validate(v, schema["items"], root, f"{path}[{i}]")
    return errors


_CACHE: dict[str, dict] = {}


def load_schema(name: str) -> dict:
    if name not in _CACHE:
        p = ASSETS_DIR / f"{name}.schema.json"
        _CACHE[name] = json.loads(p.read_text(encoding="utf-8"))
    return _CACHE[name]


def validate_record(name: str, record: dict) -> list[str]:
    return validate(record, load_schema(name))


def schema_names() -> list[str]:
    return sorted(p.name.removesuffix(".schema.json") for p in Path(ASSETS_DIR).glob("*.schema.json"))
