import tempfile
import unittest
from pathlib import Path

from fastbot.config import ConfigurationError, PermissionDenied, load_config, load_permissions


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG = (PROJECT_ROOT / "config" / "offline.toml").read_text(encoding="utf-8")
PERMISSIONS = (PROJECT_ROOT / "config" / "sources.toml").read_text(encoding="utf-8")


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "settings.toml"

    def write(self, contents: str) -> Path:
        self.path.write_text(contents, encoding="utf-8")
        return self.path

    def test_offline_configuration(self):
        config = load_config(self.write(CONFIG))
        self.assertEqual(config.schema_version, 1)
        self.assertEqual(config.mode, "offline")
        self.assertIs(config.execution_enabled, False)
        self.assertIs(config.network_enabled, False)

    def test_execution_enabled_is_rejected(self):
        config = CONFIG.replace("execution_enabled = false", "execution_enabled = true")
        with self.assertRaisesRegex(ConfigurationError, "execution_enabled must be false"):
            load_config(self.write(config))

    def test_network_enabled_is_rejected(self):
        config = CONFIG.replace("network_enabled = false", "network_enabled = true")
        with self.assertRaisesRegex(ConfigurationError, "network_enabled must be false"):
            load_config(self.write(config))

    def test_unknown_modes_are_rejected(self):
        for mode in ('"live"', '"paper"', '"research"', '"OFFLINE"', "false"):
            with self.subTest(mode=mode):
                config = CONFIG.replace('mode = "offline"', f"mode = {mode}")
                with self.assertRaisesRegex(ConfigurationError, "mode must be 'offline'"):
                    load_config(self.write(config))

    def test_invalid_settings_are_rejected(self):
        cases = {
            "unknown setting": CONFIG + "orders_enabled = false\n",
            "unknown table": CONFIG + '[credentials]\napi_key = "example"\n',
            "missing setting": CONFIG.replace("network_enabled = false\n", ""),
            "duplicate setting": CONFIG + "network_enabled = false\n",
            "numeric flag": CONFIG.replace("execution_enabled = false", "execution_enabled = 0"),
            "string flag": CONFIG.replace("execution_enabled = false", 'execution_enabled = "false"'),
            "unsupported version": CONFIG.replace("schema_version = 1", "schema_version = 2"),
            "boolean version": CONFIG.replace("schema_version = 1", "schema_version = true"),
        }
        for label, config in cases.items():
            with self.subTest(label=label), self.assertRaises(ConfigurationError):
                load_config(self.write(config))

    def test_missing_and_invalid_files_are_rejected(self):
        for loader in (load_config, load_permissions):
            with self.subTest(loader=loader.__name__):
                self.path.unlink(missing_ok=True)
                with self.assertRaises(ConfigurationError):
                    loader(self.path)
                self.path.write_bytes(b"\xff")
                with self.assertRaises(ConfigurationError):
                    loader(self.path)
                with self.assertRaises(ConfigurationError):
                    loader(self.write("[unclosed"))

    def test_permissions_are_scoped_to_the_explicit_grant(self):
        permissions = load_permissions(self.write(PERMISSIONS))
        self.assertEqual(permissions.schema_version, 1)
        permissions.require("synthetic", "replay")
        for source, use in (
            ("synthetic", "capture"),
            ("synthetic", "execute"),
            ("external", "replay"),
            ("Synthetic", "replay"),
        ):
            with self.subTest(source=source, use=use), self.assertRaises(PermissionDenied):
                permissions.require(source, use)

    def test_empty_permissions_deny_replay(self):
        for sources in ("[sources]\n", "[sources]\nsynthetic = []\n"):
            with self.subTest(sources=sources):
                permissions = load_permissions(self.write("schema_version = 1\n" + sources))
                with self.assertRaises(PermissionDenied):
                    permissions.require("synthetic", "replay")

    def test_invalid_grants_are_rejected(self):
        cases = {
            "unknown manifest setting": "schema_version = 1\nallow_all = true\n[sources]\n",
            "missing sources": "schema_version = 1\n",
            "invalid version": PERMISSIONS.replace("schema_version = 1", "schema_version = 2"),
            "wrong sources type": "schema_version = 1\nsources = []\n",
            "unknown source": PERMISSIONS + 'external = ["replay"]\n',
            "unknown use": PERMISSIONS.replace('["replay"]', '["capture"]'),
            "duplicate use": PERMISSIONS.replace('["replay"]', '["replay", "replay"]'),
            "wildcard use": PERMISSIONS.replace('["replay"]', '["*"]'),
            "wrong uses type": PERMISSIONS.replace('["replay"]', '"replay"'),
            "non-string use": PERMISSIONS.replace('["replay"]', '[true]'),
        }
        for label, manifest in cases.items():
            with self.subTest(label=label), self.assertRaises(ConfigurationError):
                load_permissions(self.write(manifest))


if __name__ == "__main__":
    unittest.main()
