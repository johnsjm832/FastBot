import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class OfflineCommandTests(unittest.TestCase):
    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "fastbot", *args], cwd=ROOT,
            text=True, capture_output=True, check=False,
        )

    def test_fixture_replays_with_one_duplicate(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["duplicate_count"], 1)
        self.assertEqual(set(summary["visible_by_kind"]), {"trade", "quote", "contract", "outcome"})

    def test_cutoff_before_fixture_is_empty(self):
        result = self.invoke("--as-of", "2000-01-01T00:00:00Z")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["visible_by_kind"], {})
        self.assertNotIn("duplicate_count", json.loads(result.stdout))

    def test_undeclared_source_is_refused(self):
        rows = json.loads((ROOT / "fixtures/synthetic.json").read_text(encoding="utf-8"))
        rows[0]["source_id"] = "unapproved"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unapproved.json"
            path.write_text(json.dumps(rows), encoding="utf-8")
            result = self.invoke("--fixture", str(path))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)

    def test_execution_enabled_config_fails_before_fixture_is_opened(self):
        config = (ROOT / "config/offline.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "enabled.toml"
            path.write_text(config.replace("execution_enabled = false", "execution_enabled = true"),
                            encoding="utf-8")
            result = self.invoke("--config", str(path), "--fixture", str(path.with_suffix(".missing")))
        self.assertEqual(result.returncode, 2)
        self.assertIn("execution_enabled", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_duplicate_json_source_field_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ambiguous.json"
            path.write_text('[{"source_id":"external","source_id":"synthetic"}]', encoding="utf-8")
            result = self.invoke("--fixture", str(path))
        self.assertEqual(result.returncode, 2)
        self.assertIn("duplicate JSON key", result.stderr)

    def test_outcome_visible_only_after_normalization(self):
        for cutoff, expected in (("12:05:20Z", 0), ("12:05:21Z", 1)):
            with self.subTest(cutoff=cutoff):
                result = self.invoke("--as-of", "2025-01-01T" + cutoff)
                self.assertEqual(result.returncode, 0, result.stderr)
                counts = json.loads(result.stdout)["visible_by_kind"]
                self.assertEqual(counts.get("outcome", 0), expected)
