#!/usr/bin/env python3
"""Explain which explicitly supplied JSON layer determines a configuration key."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from dataclasses import dataclass
from typing import Any

MAX_LAYERS = 24
MAX_BYTES = 2 * 1024 * 1024
MAX_NODES = 120_000
MAX_DEPTH = 64
POINTER_ESCAPE = re.compile(r"~[01]")
ARRAY_INDEX = re.compile(r"0|[1-9][0-9]{0,8}")


class InputError(ValueError):
    """Report a safe input failure without dumping any config contents."""


@dataclass(frozen=True)
class Node:
    value: Any
    layer: int


@dataclass(frozen=True)
class Lookup:
    node: Node | None
    blocked_at: tuple[str, ...] | None = None
    blocker: Node | None = None
    reason: str | None = None


def key_tokens(key: str) -> tuple[str, ...]:
    if not key:
        return ()
    if len(key) > 4096:
        raise InputError("key exceeds 4096 characters")
    if key.startswith("/"):
        segments = key[1:].split("/")
        if any(re.search(r"~(?:[^01]|$)", part) for part in segments):
            raise InputError("invalid JSON Pointer escape; use ~0 or ~1")
        tokens = [POINTER_ESCAPE.sub(lambda match: {"~0": "~", "~1": "/"}[match[0]], p) for p in segments]
    else:
        tokens = key.split(".")
        if not all(tokens):
            raise InputError("empty dotted segment; use JSON Pointer for empty or literal-dot keys")
    if len(tokens) > MAX_DEPTH + 1:
        raise InputError("key exceeds maximum nesting depth")
    return tuple(tokens)


def pointer(tokens: tuple[str, ...]) -> str:
    return "".join("/" + p.replace("~", "~0").replace("/", "~1") for p in tokens)


def value_type(value: Any) -> str:
    return {dict: "object", list: "array", str: "string", bool: "boolean",
            int: "number", float: "number", type(None): "null"}[type(value)]


def checked_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InputError("duplicate object key")
        result[key] = value
    return result


def nonstandard_constant(_: str) -> Any:
    raise InputError("non-standard numeric constant")


def read_layer(path: Path) -> dict[str, Any]:
    if not stat.S_ISREG(path.stat().st_mode):
        raise InputError("layer is not a regular file")
    # Recheck after open; O_NONBLOCK avoids hanging if the path changed to a FIFO.
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError("layer is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as file:
            data = file.read(MAX_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise InputError("layer exceeds 2 MiB")
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=checked_pairs,
                           parse_constant=nonstandard_constant)
    except json.JSONDecodeError as err:
        raise InputError(f"invalid JSON at line {err.lineno}, column {err.colno}") from None
    except UnicodeError:
        raise InputError("layer is not valid UTF-8") from None
    except RecursionError:
        raise InputError("layer nesting is too deep") from None
    except InputError:
        raise
    except ValueError:
        raise InputError("number exceeds Python's supported input range") from None
    if not isinstance(value, dict):
        raise InputError("layer root must be a JSON object")
    return value


def mark(value: Any, layer: int, budget: list[int], depth: int = 0) -> Node:
    if depth > MAX_DEPTH:
        raise InputError("layer nesting exceeds 64 levels")
    budget[0] -= 1
    if budget[0] < 0:
        raise InputError("layers exceed the combined 120,000-node limit")
    if isinstance(value, dict):
        value = {k: mark(v, layer, budget, depth + 1) for k, v in value.items()}
    elif isinstance(value, list):
        value = [mark(v, layer, budget, depth + 1) for v in value]
    elif isinstance(value, float) and not math.isfinite(value):
        raise InputError("number exceeds the supported finite range")
    return Node(value, layer)


def merge(base: Node, overlay: Node) -> Node:
    if not isinstance(base.value, dict) or not isinstance(overlay.value, dict):
        return overlay
    if not overlay.value:
        return base
    merged = dict(base.value)
    for key, new in overlay.value.items():
        merged[key] = merge(merged[key], new) if key in merged else new
    return Node(merged, base.layer)


def lookup(root: Node, tokens: tuple[str, ...]) -> Lookup:
    cursor = root
    for i, token in enumerate(tokens):
        actual = cursor.value
        if isinstance(actual, dict):
            if token not in actual:
                return Lookup(None, tokens[:i + 1], None, "missing-key")
            cursor = actual[token]
        elif isinstance(actual, list):
            if not ARRAY_INDEX.fullmatch(token):
                return Lookup(None, tokens[:i + 1], cursor, "invalid-index")
            index = int(token)
            if index >= len(actual):
                return Lookup(None, tokens[:i + 1], cursor, "index-out-of-range")
            cursor = actual[index]
        else:
            return Lookup(None, tokens[:i], cursor, "non-container")
    return Lookup(cursor)


def contributors(node: Node) -> set[int]:
    if not isinstance(node.value, dict) or not node.value:
        return {node.layer}
    sources: set[int] = set()
    for child in node.value.values():
        sources.update(contributors(child))
    return sources


def unwrap(node: Node) -> Any:
    if isinstance(node.value, dict):
        return {key: unwrap(value) for key, value in node.value.items()}
    if isinstance(node.value, list):
        return [unwrap(item) for item in node.value]
    return node.value


def describe(result: Lookup) -> dict[str, Any]:
    node = result.node
    if node is None:
        answer: dict[str, Any] = {
            "status": "missing", "reason": result.reason,
            "blocked_at": pointer(result.blocked_at or ()),
        }
        if result.blocker is not None:
            answer["blocking_type"] = value_type(result.blocker.value)
            answer["blocking_layer"] = result.blocker.layer
        return answer
    layers = sorted(contributors(node))
    return {
        "status": "present", "type": value_type(node.value),
        "contributors": layers, "latest_contributor": layers[-1],
        "winner": layers[0] if len(layers) == 1 else None,
    }


def changed(before: Lookup | None, after: Lookup) -> bool:
    if before is None:
        return after.node is not None or after.reason != "missing-key"
    if before.node is not None or after.node is not None:
        return before.node is not after.node
    return (before.blocked_at, before.reason) != (after.blocked_at, after.reason) or (
        before.blocker is not after.blocker
    )


def trace(paths: list[Path], tokens: tuple[str, ...], show_value: bool) -> dict[str, Any]:
    root: Node | None = None
    previous: Lookup | None = None
    history: list[dict[str, Any]] = []
    budget = [MAX_NODES]
    for layer, path in enumerate(paths, 1):
        try:
            overlay = mark(read_layer(path), layer, budget)
        except InputError as err:
            raise InputError(f"layer {layer} ({json.dumps(path.name)}): {err}") from None
        except OSError as err:
            raise InputError(f"layer {layer} ({json.dumps(path.name)}): {err.strerror}") from None
        root = overlay if root is None else merge(root, overlay)
        now = lookup(root, tokens)
        if changed(previous, now):
            row: dict[str, Any] = {"after_layer": layer, **describe(now)}
            if previous is not None and previous.node is not None:
                row["previous_type"] = value_type(previous.node.value)
            history.append(row)
        previous = now
    assert previous is not None
    final = describe(previous)
    if previous.node is not None and show_value:
        final["value"] = unwrap(previous.node)
    return {
        "schema_version": 1, "key": pointer(tokens),
        "layers": [{"layer": i, "file": path.name} for i, path in enumerate(paths, 1)],
        "values_redacted": not show_value, "result": final, "history": history,
    }


def display(report: dict[str, Any]) -> str:
    def quote(value: Any) -> str:
        return json.dumps(value, ensure_ascii=True)

    def label(layer: int) -> str:
        return f"#{layer} {quote(report['layers'][layer - 1]['file'])}"

    def status(row: dict[str, Any]) -> str:
        if row["status"] == "present":
            if row["winner"] is not None:
                return f"{row['type']} from {label(row['winner'])}"
            return f"{row['type']} composed from " + ", ".join(label(i) for i in row["contributors"])
        suffix = ""
        if "blocking_layer" in row:
            suffix = f"; {row['blocking_type']} from {label(row['blocking_layer'])}"
        return f"missing at {quote(row['blocked_at'])}: {row['reason']}{suffix}"

    rows = [f"Key {quote(report['key'])}", f"Result: {status(report['result'])}", ""]
    if "value" in report["result"]:
        rows.insert(2, f"Value: {quote(report['result']['value'])}")
    if report["history"]:
        rows.append("Trace (earliest to latest):")
        for row in report["history"]:
            prefix = f"  after {label(row['after_layer'])}: "
            old = row.get("previous_type")
            shift = f" (was {old})" if old and old != row.get("type") else ""
            rows.append(prefix + status(row) + shift)
    else:
        rows.append("No layer defined the key.")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", required=True, help="dotted path, JSON Pointer, or empty string for root")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--show-value", action="store_true", help="explicitly include the final value")
    parser.add_argument("layers", type=Path, nargs="+", help="JSON files ordered lowest to highest precedence")
    args = parser.parse_args(argv)
    try:
        if len(args.layers) > MAX_LAYERS:
            raise InputError("at most 24 layers may be supplied")
        report = trace(args.layers, key_tokens(args.key), args.show_value)
    except InputError as err:
        print(f"config-origin: {err}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=True) if args.format == "json" else display(report))
    return 0 if report["result"]["status"] == "present" else 1


if __name__ == "__main__":
    raise SystemExit(main())
