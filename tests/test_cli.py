import sys
import unittest
from io import StringIO
from unittest.mock import patch, MagicMock
from gfr_curator.cli import main

class TestCLI(unittest.TestCase):
    def setUp(self):
        # Keep the developer's .env and ~/.config/gfr-curator settings out of these tests
        patcher = patch("gfr_curator.cli.load_user_config")
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch("sys.stdout", new_callable=StringIO)
    def test_help_contains_debug_flag(self, mock_stdout):
        with patch.object(sys, "argv", ["gfr-curate", "--help"]):
            with self.assertRaises(SystemExit) as cm:
                main()
            self.assertEqual(cm.exception.code, 0)
            output = mock_stdout.getvalue()
            self.assertIn("--debug", output)
            self.assertIn("--pdf PATH", output)
            self.assertIn("Show detailed diagnostic and operational details", output)

    @patch("gfr_curator.cli.GFRCurator")
    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_pdf_flag_passed_to_curator(self, mock_is_configured, mock_curator_cls):
        mock_instance = MagicMock()
        mock_curator_cls.return_value = mock_instance

        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--pdf", "sample.pdf", "--model", "gpt-4o", "--key", "sk-test"]):
            main()
            mock_curator_cls.assert_called_once()
            call_kwargs = mock_curator_cls.call_args[1]
            self.assertEqual(call_kwargs.get("pdf_path"), "sample.pdf")
            mock_instance.execute.assert_called_once()

    @patch("gfr_curator.cli.GFRCurator")
    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_positional_pdf_argument_defers_doi_to_curator(self, mock_is_configured, mock_curator_cls):
        mock_instance = MagicMock()
        mock_curator_cls.return_value = mock_instance

        with patch("gfr_curator.cli.console.input") as mock_input:
            with patch.object(sys, "argv", ["gfr-curate", "paper.pdf", "--model", "gpt-4o", "--key", "sk-test"]):
                main()
                # No interactive DOI prompt: the curator detects the DOI from the PDF
                mock_input.assert_not_called()
                mock_curator_cls.assert_called_once()
                call_args = mock_curator_cls.call_args[0]
                call_kwargs = mock_curator_cls.call_args[1]
                self.assertFalse(call_args[0])
                self.assertEqual(call_kwargs.get("pdf_path"), "paper.pdf")
                mock_instance.execute.assert_called_once()

    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_nonexistent_pdf_flag_exits(self, mock_is_configured):
        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--pdf", "nonexistent_file_xyz.pdf", "--model", "gpt-4o", "--key", "sk-test"]):
            with self.assertRaises(SystemExit) as cm:
                main()
            self.assertEqual(cm.exception.code, 1)

    @patch("gfr_curator.cli.GFRCurator")
    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_debug_flag_passed_to_curator(self, mock_is_configured, mock_curator_cls):
        mock_instance = MagicMock()
        mock_curator_cls.return_value = mock_instance

        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--model", "gpt-4o", "--key", "sk-test", "--debug"]):
            main()
            mock_curator_cls.assert_called_once()
            call_kwargs = mock_curator_cls.call_args[1]
            self.assertTrue(call_kwargs.get("debug"))
            mock_instance.execute.assert_called_once()

    @patch("gfr_curator.cli.GFRCurator")
    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_debug_flag_default_is_false(self, mock_is_configured, mock_curator_cls):
        mock_instance = MagicMock()
        mock_curator_cls.return_value = mock_instance

        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--model", "gpt-4o", "--key", "sk-test"]):
            main()
            mock_curator_cls.assert_called_once()
            call_kwargs = mock_curator_cls.call_args[1]
            self.assertFalse(call_kwargs.get("debug"))

    @patch("gfr_curator.validator.validate_yaml_file")
    def test_validate_with_debug_flag(self, mock_validate):
        mock_validate.return_value = (True, [])
        with patch.object(sys, "argv", ["gfr-curate", "--validate", "test.yml", "--debug"]):
            with self.assertRaises(SystemExit) as cm:
                main()
            self.assertEqual(cm.exception.code, 0)
            mock_validate.assert_called_once()
            call_kwargs = mock_validate.call_args[1]
            self.assertTrue(call_kwargs.get("debug"))

    @patch("gfr_curator.cli.GFRCurator")
    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_llm_timeout_flag_passed_to_curator(self, mock_is_configured, mock_curator_cls):
        mock_instance = MagicMock()
        mock_curator_cls.return_value = mock_instance

        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--model", "gpt-4o", "--key", "sk-test", "--llm-timeout", "240"]):
            main()
            call_kwargs = mock_curator_cls.call_args[1]
            self.assertEqual(call_kwargs.get("llm_timeout"), 240)
            mock_instance.execute.assert_called_once()

    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_invalid_llm_timeout_exits(self, mock_is_configured):
        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--llm-timeout", "abc"]):
            with self.assertRaises(SystemExit) as cm:
                main()
            self.assertEqual(cm.exception.code, 2)

    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_unknown_flag_is_rejected(self, mock_is_configured):
        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--modle", "gpt-4o"]):
            with self.assertRaises(SystemExit) as cm:
                main()
            self.assertEqual(cm.exception.code, 2)

    @patch("gfr_curator.cli.GFRCurator")
    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_no_mcp_flag(self, mock_is_configured, mock_curator_cls):
        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--model", "gpt-4o", "--key", "k", "--no-mcp"]):
            main()
        self.assertFalse(mock_curator_cls.call_args[1]["use_mcp"])
        self.assertEqual(mock_curator_cls.call_args[0][0], "10.1093/jxb/erw425")

    @patch("gfr_curator.cli.GFRCurator")
    @patch("gfr_curator.cli.is_configured", return_value=True)
    def test_curation_error_exits_1_with_message(self, mock_is_configured, mock_curator_cls):
        from gfr_curator.errors import LLMError
        mock_curator_cls.return_value.execute.side_effect = LLMError("LLM request failed for gpt-4o: [quota]", hint="Try --configure")
        with patch.object(sys, "argv", ["gfr-curate", "10.1093/jxb/erw425", "--model", "gpt-4o", "--key", "k"]), \
             patch("gfr_curator.cli.console.print") as mock_print:
            with self.assertRaises(SystemExit) as cm:
                main()
        self.assertEqual(cm.exception.code, 1)
        printed = " ".join(str(c.args[0]) for c in mock_print.call_args_list if c.args)
        self.assertIn("LLM request failed for gpt-4o", printed)
        self.assertIn("Try --configure", printed)

if __name__ == "__main__":
    unittest.main()
