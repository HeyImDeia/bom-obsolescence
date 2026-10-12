"""Shared settings file behavior across every external-service adapter."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bom_scaffold.settings import ENV_KEYS, SettingsError, load_environment


class LoadEnvironmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.env_file = Path(self._temp.name) / ".bom-obsolescence.env"

    def write(self, text: str) -> Path:
        self.env_file.write_text(text, encoding="utf-8")
        return self.env_file

    def test_one_loader_reads_every_settings_family(self) -> None:
        path = self.write(
            "DIGIKEY_CLIENT_ID=digikey-id\n"
            "NEXAR_CLIENT_ID=nexar-id\n"
            "VLLM_MODEL=Qwen/Qwen3-8B-AWQ\n"
            "NIMBLE_MODEL=nimble\n"
            "W4_CACHE_PATH=cache.sqlite3\n"
            "SOMETHING_ELSE=ignored\n"
        )

        with mock.patch.dict(os.environ, {}, clear=True):
            load_environment(path)

            self.assertEqual(os.environ["DIGIKEY_CLIENT_ID"], "digikey-id")
            self.assertEqual(os.environ["NEXAR_CLIENT_ID"], "nexar-id")
            self.assertEqual(os.environ["VLLM_MODEL"], "Qwen/Qwen3-8B-AWQ")
            self.assertEqual(os.environ["NIMBLE_MODEL"], "nimble")
            self.assertEqual(os.environ["W4_CACHE_PATH"], "cache.sqlite3")
            self.assertNotIn("SOMETHING_ELSE", os.environ)

    def test_process_environment_wins(self) -> None:
        path = self.write("NEXAR_CLIENT_ID=from-file\n")
        with mock.patch.dict(os.environ, {"NEXAR_CLIENT_ID": "from-shell"}, clear=True):
            load_environment(path)
            self.assertEqual(os.environ["NEXAR_CLIENT_ID"], "from-shell")

    def test_ignores_comments_blanks_empty_values_and_unquoted_noise(self) -> None:
        path = self.write(
            "# a comment\n"
            "\n"
            "not-an-assignment\n"
            'NEXAR_CLIENT_SECRET="quoted value"\n'
            "NEXAR_SCOPE=   \n"
        )
        with mock.patch.dict(os.environ, {}, clear=True):
            load_environment(path)
            self.assertEqual(os.environ["NEXAR_CLIENT_SECRET"], "quoted value")
            self.assertNotIn("NEXAR_SCOPE", os.environ)

    def test_missing_file_is_not_an_error(self) -> None:
        missing = Path(self._temp.name) / "absent.env"
        with mock.patch.dict(os.environ, {}, clear=True):
            load_environment(missing)
            self.assertNotIn("NEXAR_CLIENT_ID", os.environ)

    def test_unreadable_file_reports_a_coded_error(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            load_environment(Path(self._temp.name))
        self.assertEqual(caught.exception.code, "settings_invalid")

    def test_example_file_lists_every_supported_key(self) -> None:
        example = Path(__file__).resolve().parents[1] / ".bom-obsolescence.env.example"
        listed = {
            line.split("=", 1)[0].strip()
            for line in example.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#") and "=" in line
        }
        self.assertEqual(listed, set(ENV_KEYS))

    def test_loader_leaves_the_hand_edited_file_untouched(self) -> None:
        text = "DIGIKEY_CLIENT_ID=digikey-id\n# keep me\n"
        path = self.write(text)
        with mock.patch.dict(os.environ, {}, clear=True):
            load_environment(path)
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_the_run_switch_is_never_read_from_the_file(self) -> None:
        path = self.write("W4_LIVE_CALLS=true\n")
        with mock.patch.dict(os.environ, {}, clear=True):
            load_environment(path)
            self.assertNotIn("W4_LIVE_CALLS", os.environ)


class OneLoaderTests(unittest.TestCase):
    def test_every_service_adapter_uses_the_shared_loader(self) -> None:
        from bom_scaffold.alternatives import cache
        from bom_scaffold.clients import digikey, model_client, nexar

        for module in (digikey, model_client, nexar, cache):
            with self.subTest(module=module.__name__):
                self.assertIs(module.load_environment, load_environment)

    def test_refreshed_tokens_live_in_their_own_file(self) -> None:
        from bom_scaffold.clients.digikey_tokens import DEFAULT_TOKEN_FILE
        from bom_scaffold.settings import DEFAULT_ENV_FILE

        self.assertNotEqual(DEFAULT_TOKEN_FILE, DEFAULT_ENV_FILE)


REPOSITORY = Path(__file__).resolve().parents[1]


class SetupFilesTests(unittest.TestCase):
    def test_one_requirements_file_covers_every_dependency(self) -> None:
        self.assertFalse((REPOSITORY / "requirements-pcn.txt").exists())
        lines = (REPOSITORY / "requirements.txt").read_text(encoding="utf-8").splitlines()
        names = set()
        for line in lines:
            requirement = line.split("#", 1)[0].strip()
            for separator in (">", "=", "<", "~"):
                requirement = requirement.split(separator, 1)[0]
            if requirement:
                names.add(requirement.strip())
        self.assertEqual(names, {"openpyxl", "python-calamine", "pypdf"})

    def test_tunnel_script_forwards_the_local_model_port(self) -> None:
        script = (REPOSITORY / "scripts" / "model_tunnel.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn("127.0.0.1:8000:127.0.0.1:8000", script)
        self.assertIn("127.0.0.1:11434:127.0.0.1:11434", script)
        self.assertIn("-N", script)

    def test_python_never_starts_ssh(self) -> None:
        for source in (REPOSITORY / "bom_scaffold").rglob("*.py"):
            with self.subTest(module=source.name):
                self.assertNotIn("subprocess", source.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
