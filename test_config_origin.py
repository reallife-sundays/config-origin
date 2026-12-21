from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import config_origin

HERE = Path(__file__).resolve().parent


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def cli(self, key: str, values: list, *options: str) -> subprocess.CompletedProcess:
        filenames = []
        for i, value in enumerate(values, 1):
            path = self.root / f"layer{i}.json"
            if isinstance(value, bytes):
                path.write_bytes(value)
            else:
                path.write_text(json.dumps(value), encoding="utf-8")
            filenames.append(str(path))
        return subprocess.run(
            [sys.executable, str(HERE / "config_origin.py"), "--key", key,
             "--format", "json", *options, *filenames],
            capture_output=True, text=True, check=False,
        )

    def result(self, key: str, values: list, *options: str, code: int = 0) -> dict:
        run = self.cli(key, values, *options)
        self.assertEqual(run.returncode, code, run.stderr)
        self.assertEqual(run.stderr, "")
        return json.loads(run.stdout)

    def test_override_and_type_transition(self) -> None:
        report = self.result("service.timeout", [{"service": {"timeout": 1}}, {"service": {"timeout": "short"}}])
        self.assertEqual(report["key"], "/service/timeout")
        self.assertEqual(report["result"], {
            "status": "present", "type": "string", "winner": 2,
            "latest_contributor": 2, "contributors": [2],
        })
        self.assertEqual(report["history"][1]["previous_type"], "number")

    def test_unrelated_patch_does_not_change_trace(self) -> None:
        report = self.result("service.timeout", [{"service": {"timeout": 1}}, {"service": {"host": "test"}}])
        self.assertEqual(len(report["history"]), 1)
        self.assertEqual(report["result"]["winner"], 1)

    def test_mixed_object_and_full_override(self) -> None:
        a = {"cfg": {"first": 1, "second": {"x": 1}}}
        b = {"cfg": {"second": {"y": 2}}}
        report = self.result("cfg", [a, b])
        self.assertIsNone(report["result"]["winner"])
        self.assertEqual(report["result"]["contributors"], [1, 2])
        c = {"cfg": {"first": False, "second": []}}
        overridden = self.result("cfg", [a, b, c])
        self.assertEqual(overridden["result"]["winner"], 3)

    def test_empty_object_patch_is_noop_unless_replacing_scalar(self) -> None:
        report = self.result("item", [{"item": {"x": True}}, {"item": {}},
                                      {"item": 3}, {"item": {}}])
        self.assertEqual([x["after_layer"] for x in report["history"]], [1, 3, 4])
        self.assertEqual(report["result"]["winner"], 4)

    def test_array_replaces_does_not_merge(self) -> None:
        report = self.result("/data/1/name", [{"data": [{"name": "a"}, {"name": "b"}]}, {"data": [{}]}], code=1)
        self.assertEqual(report["result"]["reason"], "index-out-of-range")
        self.assertEqual(report["result"]["blocked_at"], "/data/1")
        self.assertEqual(report["result"]["blocking_layer"], 2)

    def test_array_paths_and_decimal_only_indexes(self) -> None:
        docs = [{"items": [{"code": 9}, {"code": 13}]}]
        self.assertEqual(self.result("/items/0/code", docs)["result"]["winner"], 1)
        for key in ("/items/00", "/items/-", "/items/+1", "/items/١"):
            with self.subTest(key=key):
                self.assertEqual(self.result(key, docs, code=1)["result"]["reason"], "invalid-index")

    def test_null_blocks_child_and_is_a_value(self) -> None:
        docs = [{"a": {"b": True}}, {"a": None}]
        parent = self.result("/a", docs, "--show-value")
        self.assertEqual(parent["result"]["type"], "null")
        self.assertIsNone(parent["result"]["value"])
        child = self.result("/a/b", docs, code=1)
        self.assertEqual(child["result"]["blocked_at"], "/a")
        self.assertEqual(child["result"]["blocking_type"], "null")
        self.assertEqual(child["result"]["blocking_layer"], 2)

    def test_children_do_not_reappear_after_container_replacement(self) -> None:
        report = self.result("/a/old", [{"a": {"old": 1}}, {"a": False}, {"a": {"new": 2}}], code=1)
        self.assertEqual([x["status"] for x in report["history"]], ["present", "missing", "missing"])
        self.assertEqual(report["result"]["reason"], "missing-key")
        self.assertEqual(report["result"]["blocked_at"], "/a/old")

    def test_escaped_pointer_empty_key_literal_dot(self) -> None:
        docs = [{"a.b": {"x/y": {"~0": {"": 4}}}}]
        p = "/a.b/x~1y/~00/"
        report = self.result(p, docs, "--show-value")
        self.assertEqual(report["key"], p)
        self.assertEqual(report["result"]["value"], 4)
        self.assertEqual(self.result("/", [{"": True}])["result"]["type"], "boolean")

    def test_value_redaction_and_opt_in_final_only(self) -> None:
        docs = [{"a": "PRIVATE-OLD"}, {"a": "PRIVATE-NEW"}]
        raw = self.cli("a", docs).stdout
        self.assertNotIn("PRIVATE-", raw)
        raw_show = self.cli("a", docs, "--show-value").stdout
        self.assertIn("PRIVATE-NEW", raw_show)
        self.assertNotIn("PRIVATE-OLD", raw_show)

    def test_same_value_reasserted_changes_provenance(self) -> None:
        report = self.result("a", [{"a": True}, {"a": True}])
        self.assertEqual([x["winner"] for x in report["history"]], [1, 2])

    def test_duplicate_invalid_nonfinite_and_nonobject_inputs_are_safe(self) -> None:
        for bad in (b'{"PRIVATE": 1, "PRIVATE": 2}', b'{"a":NaN}', b'{"a":1e999}',
                    b'[0]', b'{"PRIVATE": }', b'\xff'):
            with self.subTest(bad=bad):
                run = self.cli("a", [bad])
                self.assertEqual(run.returncode, 2)
                self.assertIn("layer 1", run.stderr)
                self.assertNotIn("PRIVATE", run.stderr)
                self.assertEqual(run.stdout, "")

    def test_pointer_input_errors_and_root(self) -> None:
        self.assertEqual(self.cli("/a~2", [{"a": 1}]).returncode, 2)
        self.assertEqual(self.cli("a..b", [{"a": 1}]).returncode, 2)
        root = self.result("", [b'\xef\xbb\xbf{"a": 1}', {"b": True}], "--show-value")
        self.assertEqual(root["result"]["value"], {"a": 1, "b": True})

    def test_limits_and_directory_rejection(self) -> None:
        self.assertEqual(self.cli("a", [b"x" * (config_origin.MAX_BYTES + 1)]).returncode, 2)
        self.assertEqual(self.cli("a", [{}] * (config_origin.MAX_LAYERS + 1)).returncode, 2)
        nested = b'{"a":' * (config_origin.MAX_DEPTH + 3) + b"0" + (
            b"}" * (config_origin.MAX_DEPTH + 3)
        )
        self.assertEqual(self.cli("a", [nested]).returncode, 2)
        run = subprocess.run(
            [sys.executable, str(HERE / "config_origin.py"), "--key", "a", str(self.root)],
            capture_output=True, text=True,
        )
        self.assertEqual(run.returncode, 2)
        self.assertIn("not a regular file", run.stderr)

    def test_demo_matches_documented_text(self) -> None:
        run = subprocess.run([sys.executable, str(HERE / "demo.py")], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('string from #2 "development.json" (was number)', run.stdout)
        self.assertIn('object composed from #2 "development.json", #3 "workstation.json"', run.stdout)


if __name__ == "__main__":
    unittest.main()
