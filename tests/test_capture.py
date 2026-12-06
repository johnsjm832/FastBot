import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fastbot.capture import require_grants


class CaptureCommandTests(unittest.TestCase):
    def test_empty_grants_fail_before_database_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "capture.sqlite"
            result = subprocess.run(
                [sys.executable, "-m", "fastbot.capture", "live", "--db", str(database),
                 "--permissions", "config/capture.example.toml"], capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("missing authorization", result.stderr)
            self.assertFalse(database.exists())

    def test_explicit_grant_is_venue_specific(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "grants.toml"
            path.write_text('schema_version=1\n[grants]\nkraken="test evidence"\n')
            require_grants(path, ["kraken"])
            with self.assertRaises(ValueError):
                require_grants(path, ["binance_us"])

    def test_fixture_command(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "capture.sqlite"
            result = subprocess.run(
                [sys.executable, "-m", "fastbot.capture", "replay", "--db", str(database)],
                text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["frames_submitted"], 5)
            self.assertTrue(database.exists())
            repeat = subprocess.run(result.args, text=True, capture_output=True)
            self.assertEqual(repeat.returncode, 0, repeat.stderr)
            with sqlite3.connect(database) as db:
                counts = dict(db.execute("SELECT venue, COUNT(*) FROM trades GROUP BY venue"))
                self.assertEqual(counts, {"binance_us": 2, "kraken": 2})
                self.assertEqual(db.execute("SELECT COUNT(*) FROM raw_frames").fetchone()[0], 5)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM notices WHERE kind='sequence_gap'").fetchone()[0], 1)
