---
name: config-origin
description: Trace which explicitly chosen JSON configuration layer supplies a setting, why an override disappears, or where its type changes. Use when debugging defaults and ordered JSON overlays without revealing config values.
---

# Config Origin

1. Confirm the application loads the given files in the supplied order, lowest to highest precedence. If the order or the application's merge semantics are unknown, report that rather than guessing. This helper models recursive object overlays; arrays and all non-objects replace wholesale. It does not model environment overrides, application coercion, or alternate merge rules.
2. Run `python3 <skill-directory>/config_origin.py --key <path> <lowest.json> ... <highest.json>` with only the files authorized for the task. Use JSON Pointer for keys containing dots, slashes, or tildes. Leave values redacted; don't open the underlying values or use `--show-value` unless they are necessary and the user specifically asks.
3. Explain the winning layer, any type change, and the precise location of a blocking parent or out-of-range index. If a parent object is composed from multiple layers, name its contributors instead of claiming the latest layer supplied the entire object.
4. Distinguish the computed result from the application's observed runtime state. If they differ, check the application's documented resolution rules before proposing edits. The helper is read-only and does not discover or change config on its own.

Use `--format json` when a structured provenance trace is needed. See `README.md` for exit codes and limitations.
