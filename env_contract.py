#!/usr/bin/env python3
"""Validate process environment values against a small, explicit JSON contract."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping

VERSION = "1.0.0"
EXIT_OK = 0
EXIT_VIOLATION = 1
EXIT_INPUT_ERROR = 2
_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_INTEGER_RE = re.compile(r"[+-]?\d+\Z")
_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z")
_TYPES = {"string", "integer", "number", "boolean"}
_SCHEMA_KEYS = {"$schema", "title", "description", "variables"}
_VARIABLE_KEYS = {"required", "type", "minimum", "maximum", "min_length", "max_length", "non_empty", "choices"}


class ContractInputError(Exception):
    """A schema or explicitly requested env file is malformed or unreadable."""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _schema_error(where: str, reason: str) -> ContractInputError:
    return ContractInputError(f"{where}: {reason}")


def validate_schema(data: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(data, dict):
        raise _schema_error("schema", "expected a JSON object")
    unknown = set(data) - _SCHEMA_KEYS
    if unknown:
        raise _schema_error("schema", f"unknown field(s): {', '.join(sorted(unknown))}")
    variables = data.get("variables")
    if not isinstance(variables, dict) or not variables:
        raise _schema_error("schema.variables", "expected a non-empty object")
    result: dict[str, dict[str, Any]] = {}
    for name, raw in variables.items():
        where = f"schema.variables.{name}"
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise _schema_error("schema.variables", f"invalid environment variable name: {name!r}")
        if not isinstance(raw, dict):
            raise _schema_error(where, "expected an object")
        unknown = set(raw) - _VARIABLE_KEYS
        if unknown:
            raise _schema_error(where, f"unknown field(s): {', '.join(sorted(unknown))}")
        if "required" not in raw or not isinstance(raw["required"], bool):
            raise _schema_error(where, "'required' must be true or false")
        kind = raw.get("type")
        if not isinstance(kind, str) or kind not in _TYPES:
            raise _schema_error(where, "'type' must be string, integer, number, or boolean")
        spec = dict(raw)
        for key in ("minimum", "maximum"):
            if key in spec:
                value = spec[key]
                if not _is_number(value) or (kind == "integer" and not isinstance(value, int)):
                    raise _schema_error(where, f"'{key}' must be a finite {'integer' if kind == 'integer' else 'number'}")
        if "minimum" in spec and "maximum" in spec and spec["minimum"] > spec["maximum"]:
            raise _schema_error(where, "'minimum' cannot exceed 'maximum'")
        for key in ("min_length", "max_length"):
            if key in spec and (not isinstance(spec[key], int) or isinstance(spec[key], bool) or spec[key] < 0):
                raise _schema_error(where, f"'{key}' must be a non-negative integer")
        if "min_length" in spec and "max_length" in spec and spec["min_length"] > spec["max_length"]:
            raise _schema_error(where, "'min_length' cannot exceed 'max_length'")
        if "non_empty" in spec and not isinstance(spec["non_empty"], bool):
            raise _schema_error(where, "'non_empty' must be true or false")
        if any(k in spec for k in ("min_length", "max_length", "non_empty", "choices")) and kind != "string":
            raise _schema_error(where, "string constraints require type 'string'")
        if "choices" in spec and (not isinstance(spec["choices"], list) or not spec["choices"] or any(not isinstance(v, str) for v in spec["choices"])):
            raise _schema_error(where, "'choices' must be a non-empty array of strings")
        result[name] = spec
    return result


def load_schema(path: str | os.PathLike[str]) -> dict[str, dict[str, Any]]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ContractInputError(f"cannot read schema file: {exc}") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ContractInputError(f"invalid schema JSON at line {exc.lineno}, column {exc.colno}") from None
    return validate_schema(data)


def load_env_file(path: str | os.PathLike[str]) -> dict[str, str]:
    """Read only a deliberately small dotenv subset; never execute or expand it."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ContractInputError(f"cannot read explicitly requested env file: {exc}") from None
    result: dict[str, str] = {}
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ContractInputError(f"env file line {lineno}: expected NAME=VALUE")
        name, value = line.split("=", 1)
        name = name.strip()
        if not _NAME_RE.fullmatch(name):
            raise ContractInputError(f"env file line {lineno}: invalid variable name")
        if name in result:
            raise ContractInputError(f"env file line {lineno}: duplicate variable {name}")
        value = value.strip()
        if value.startswith(("'", '"')):
            quote = value[0]
            if len(value) < 2 or value[-1] != quote:
                raise ContractInputError(f"env file line {lineno}: unmatched quote")
            value = value[1:-1]
        result[name] = value
    return result


def _parse_value(name: str, value: str, spec: Mapping[str, Any]) -> tuple[Any | None, str | None]:
    kind = spec["type"]
    parsed: Any
    if kind == "string":
        parsed = value
    elif kind == "integer":
        if not _INTEGER_RE.fullmatch(value.strip()):
            return None, "must be an integer"
        parsed = int(value.strip())
    elif kind == "number":
        normalized = value.strip()
        if not _NUMBER_RE.fullmatch(normalized):
            return None, "must be a number"
        parsed = float(normalized)
        if not math.isfinite(parsed):
            return None, "must be a finite number"
    else:
        normalized = value.strip().lower()
        if normalized not in ("true", "false"):
            return None, "must be true or false"
        parsed = normalized == "true"

    if kind == "string":
        if spec.get("non_empty") and not parsed.strip():
            return None, "must not be empty"
        if "min_length" in spec and len(parsed) < spec["min_length"]:
            return None, f"must be at least {spec['min_length']} characters long"
        if "max_length" in spec and len(parsed) > spec["max_length"]:
            return None, f"must be at most {spec['max_length']} characters long"
        if "choices" in spec and parsed not in spec["choices"]:
            return None, "must match one of the allowed choices"
    else:
        if "minimum" in spec and parsed < spec["minimum"]:
            return None, f"must be at least {spec['minimum']}"
        if "maximum" in spec and parsed > spec["maximum"]:
            return None, f"must be at most {spec['maximum']}"
    return parsed, None


def validate_environment(specs: Mapping[str, Mapping[str, Any]], environ: Mapping[str, str]) -> list[str]:
    """Return safe diagnostics only: names and rules, never supplied values."""
    errors: list[str] = []
    for name, spec in specs.items():
        if name not in environ:
            if spec["required"]:
                errors.append(f"{name}: required variable is missing")
            continue
        _, problem = _parse_value(name, environ[name], spec)
        if problem:
            errors.append(f"{name}: {problem}")
    return errors


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="env-contract",
        description="Check environment variables against a JSON contract. Values are never printed.",
        epilog="By default only this process's environment is checked; env files are read only with --env-file.",
    )
    parser.add_argument("schema", help="path to a JSON contract file")
    parser.add_argument("--env-file", metavar="PATH", help="explicitly load a simple dotenv file (never shell-executed)")
    parser.add_argument("--version", action="version", version=f"env-contract {VERSION}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        specs = load_schema(args.schema)
        environ = dict(os.environ) if args.env_file is None else load_env_file(args.env_file)
    except ContractInputError as exc:
        print(f"env-contract: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    errors = validate_environment(specs, environ)
    if errors:
        print("Environment contract failed:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return EXIT_VIOLATION
    present = sum(name in environ for name in specs)
    print(f"Environment contract satisfied ({present} of {len(specs)} declared variables present).")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
