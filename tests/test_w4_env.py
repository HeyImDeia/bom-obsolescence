"""W4's settings loader: whitelist, precedence and failure reporting."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bom_scaffold.w4_env import W4EnvironmentError, load_w4_environment


class LoadW4EnvironmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.env_file = Path(self._temp.name) / ".bom-obsolescence.env"

    def write(self, text: str) -> Path:
        self.env_file.write_text(text, encoding="utf-8")
        return self.env_file

    def test_loads_only_whitelisted_names(self) -> None:
        path = self.write(
            "NEXAR_CLIENT_ID=id-from-file\n"
            "VLLM_MODEL=Qwen/Qwen3-8B-AWQ\n"
            "DIGIKEY_CLIENT_ID=belongs-to-w3\n"
            "SOMETHING_ELSE=ignored\n"
        )
        with mock.patch.dict(os.environ, {}, clear=True):
            load_w4_environment(path)
            self.assertEqual(os.environ["NEXAR_CLIENT_ID"], "id-from-file")
            self.assertEqual(os.environ["VLLM_MODEL"], "Qwen/Qwen3-8B-AWQ")
            # W3 owns the DIGIKEY_* names; W4's loader must not touch them.
            self.assertNotIn("DIGIKEY_CLIENT_ID", os.environ)
            self.assertNotIn("SOMETHING_ELSE", os.environ)

    def test_process_environment_wins(self) -> None:
        path = self.write("NEXAR_CLIENT_ID=from-file\n")
        with mock.patch.dict(os.environ, {"NEXAR_CLIENT_ID": "from-shell"}, clear=True):
            load_w4_environment(path)
            self.assertEqual(os.environ["NEXAR_CLIENT_ID"], "from-shell")

    def test_ignores_comments_blanks_and_quotes(self) -> None:
        path = self.write(
            "# a comment\n"
            "\n"
            "   \n"
            "not-an-assignment\n"
            'NEXAR_CLIENT_SECRET="quoted value"\n'
            "NEXAR_SCOPE=   \n"
        )
        with mock.patch.dict(os.environ, {}, clear=True):
            load_w4_environment(path)
            self.assertEqual(os.environ["NEXAR_CLIENT_SECRET"], "quoted value")
            self.assertNotIn("NEXAR_SCOPE", os.environ)

    def test_missing_file_is_not_an_error(self) -> None:
        missing = Path(self._temp.name) / "absent.env"
        with mock.patch.dict(os.environ, {}, clear=True):
            load_w4_environment(missing)
            self.assertNotIn("NEXAR_CLIENT_ID", os.environ)

    def test_unreadable_file_reports_a_coded_error(self) -> None:
        directory = Path(self._temp.name)
        with self.assertRaises(W4EnvironmentError) as caught:
            load_w4_environment(directory)
        self.assertEqual(caught.exception.code, "w4_configuration_invalid")


if __name__ == "__main__":
    unittest.main()
