# Config Origin

**Know which JSON layer supplied a setting without printing the setting.**

Config Origin explains ordered overlays: which file won, whether a parent removed the path, and when a setting changed type. It is an offline Python CLI and an optional Codex skill. It does not run the app, discover files, read process environment variables, or change anything.

## Try it

Python 3.10+; no packages to install.

```sh
python3 demo.py
python3 config_origin.py --key network.timeout defaults.json development.json local.json
python3 config_origin.py --key /features/1 --format json defaults.json development.json
```

The generated demo shows a number overridden by a string and a parent object assembled by different layers:

```text
Key "/network/timeout"
Result: string from #2 "development.json"

Trace (earliest to latest):
  after #1 "defaults.json": number from #1 "defaults.json"
  after #2 "development.json": string from #2 "development.json" (was number)
```

The order is **lowest precedence first**. Paths in the output use one-based layer numbers and basenames, so layers with the same basename remain distinguishable. Use dot notation for simple keys or [JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901) for literal dots, slashes, or empty keys. For example, `/a.b/x~1y/~0z` addresses keys `a.b`, `x/y`, and `~z`. Use `--key ''` for the whole root.

## Merge model

- An object over an object merges recursively. An empty object over an existing object does nothing.
- Arrays replace as whole values. Indexes resolve after merging, never element by element across layers.
- Strings, numbers, booleans and `null` replace the old value entirely, including any children. `null` is a present value, not a deletion operator.
- A non-object over an object, or an object over a non-object, replaces the old value; descendants omitted by the replacement do not reappear.
- Assigning the same scalar again still changes its provenance. A composed object has **contributors**, not one winner. The JSON result has a null `winner` for a mixed object and a `latest_contributor` for convenience.
- History includes changes in resolved value/provenance or why lookup is blocked; ineffective layers are omitted. An array index must be decimal, nonnegative, and without leading zeroes, except `0`.

Each file's root must be a JSON object; duplicate keys, non-finite numbers, oversized inputs, and overly deep structures are rejected. This is a declared merge model, not an emulator for frameworks with interpolation, environment/CLI precedence, application defaults, TOML/YAML, or array concatenation.

## Privacy and automation

Values are not printed by default, even with `--format json`. Reports still show the **requested key**, basenames, and type/source information; review those before sharing. Only `--show-value` exposes the **final** value, never historical values. Avoid that flag in logs for real configurations.

Exit codes: **0** path resolved; **1** path missing or blocked; **2** input or CLI error. JSON output uses `schema_version: 1`. Bounds: 24 layers, 2 MiB per file, 64 levels, 120,000 nodes combined. JSON files are read as UTF-8 (a BOM is accepted).

## Use with Codex

From an existing checkout, copy this project's directory into `.agents/skills/config-origin` in the project where you need it, or clone into that path:

```sh
git clone https://github.com/reallife-sundays/config-origin.git .agents/skills/config-origin
```

In a new Codex session: “Use `$config-origin` to explain `network.timeout` in these three files; do not show values.”

Run the tests with `python3 -m unittest -v`. MIT licensed.
