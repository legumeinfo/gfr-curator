import os
import unittest
from unittest.mock import patch, MagicMock
from gfr_curator.llm import (
    normalize_model_name,
    parse_llm_json_response,
    prepare_full_text_excerpt,
    query_llm,
)
from gfr_curator.cli import is_local_model, get_provider_info, resolve_api_key

class TestLLM(unittest.TestCase):
    def test_normalize_model_name(self):
        self.assertEqual(normalize_model_name("gemini-flash-lite-latest"), "gemini/gemini-flash-lite-latest")
        self.assertEqual(normalize_model_name("gemini/gemini-flash-lite-latest"), "gemini/gemini-flash-lite-latest")
        self.assertEqual(normalize_model_name("gpt-4o"), "gpt-4o")
        self.assertEqual(normalize_model_name("claude-3-5-sonnet"), "claude-3-5-sonnet")
        self.assertEqual(normalize_model_name("ollama/llama3"), "ollama/llama3")
        self.assertIsNone(normalize_model_name(None))

    def test_parse_llm_json_response_array(self):
        raw = '[{"gene_symbols": ["GmCIF1"], "scientific_name": "Glycine max"}]'
        res = parse_llm_json_response(raw)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])

    def test_parse_llm_json_response_wrapped_markdown(self):
        raw = '```json\n[{"gene_symbols": ["GmCIF1"]}]\n```'
        res = parse_llm_json_response(raw)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])

    def test_parse_llm_json_response_dict_with_genes_key(self):
        raw = '{"genes": [{"gene_symbols": ["GmCIF1"]}]}'
        res = parse_llm_json_response(raw)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])

    def test_parse_llm_json_response_single_dict(self):
        raw = '{"gene_symbols": ["GmCIF1"], "scientific_name": "Glycine max"}'
        res = parse_llm_json_response(raw)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])

    def test_parse_llm_json_response_empty(self):
        with self.assertRaises(ValueError):
            parse_llm_json_response("")

    def test_parse_llm_json_response_empty_genes_array(self):
        raw = '{"genes": []}'
        res = parse_llm_json_response(raw)
        self.assertEqual(res, [])

    @patch("gfr_curator.llm.litellm.completion")
    def test_query_llm_success(self, mock_completion):
        mock_response = MagicMock()
        mock_response.choices = [
            MagicMock(message=MagicMock(content='[{"gene_symbols": ["GmCIF1"], "scientific_name": "Glycine max"}]'))
        ]
        mock_completion.return_value = mock_response

        res = query_llm("abstract text", api_key="test-key", model="gpt-4o")
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])
        mock_completion.assert_called_once()
        call_kwargs = mock_completion.call_args[1]
        self.assertEqual(call_kwargs["model"], "gpt-4o")
        self.assertEqual(call_kwargs["api_key"], "test-key")

    @patch("gfr_curator.llm.litellm.completion")
    def test_query_llm_debug_mode(self, mock_completion):
        mock_response = MagicMock()
        mock_msg = MagicMock()
        mock_msg.content = '[{"gene_symbols": ["GmCIF1"], "scientific_name": "Glycine max", "reasoning": "Identified GmCIF1 based on functional assay"}]'
        mock_msg.reasoning_content = "Analysis indicates GmCIF1 is the primary gene."
        mock_response.choices = [MagicMock(message=mock_msg)]
        mock_usage = MagicMock()
        mock_usage.prompt_tokens = 120
        mock_usage.completion_tokens = 45
        mock_usage.total_tokens = 165
        mock_usage.completion_tokens_details = MagicMock(reasoning_tokens=20)
        mock_response.usage = mock_usage
        mock_completion.return_value = mock_response

        res = query_llm("abstract text", api_key="test-key", model="gpt-4o", debug=True)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])
        self.assertEqual(res[0]["reasoning"], "Identified GmCIF1 based on functional assay")

    def test_is_local_model(self):
        self.assertTrue(is_local_model("ollama/llama3"))
        self.assertTrue(is_local_model("local/model"))
        self.assertFalse(is_local_model("gpt-4o"))
        self.assertFalse(is_local_model("gemini/gemini-2.5-flash"))
        self.assertFalse(is_local_model(None))

    def test_get_provider_info(self):
        name, env, url = get_provider_info("gpt-4o")
        self.assertEqual(name, "OpenAI")
        self.assertEqual(env, "OPENAI_API_KEY")

        name, env, url = get_provider_info("claude-3-5-sonnet")
        self.assertEqual(name, "Anthropic")
        self.assertEqual(env, "ANTHROPIC_API_KEY")

        name, env, url = get_provider_info(None)
        self.assertEqual(name, "Gemini")
        self.assertEqual(env, "GEMINI_API_KEY")

    def test_format_friendly_error_json_error(self):
        from gfr_curator.llm import format_friendly_error

        # 1. 503 Service unavailable with embedded JSON
        raw_503 = '''litellm.ServiceUnavailableError: GeminiException - {
  "error": {
    "code": 503,
    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
    "status": "UNAVAILABLE"
  }
}'''
        res = format_friendly_error(raw_503)
        self.assertEqual(res, "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.")

        # 2. 404 Deprecated model with embedded JSON
        raw_404 = '''litellm.NotFoundError: GeminiException - {
  "error": {
    "code": 404,
    "message": "This model models/gemini-2.5-flash is no longer available to new users.",
    "status": "NOT_FOUND"
  }
}'''
        self.assertEqual(format_friendly_error(raw_404), "This model models/gemini-2.5-flash is no longer available to new users.")

        # 3. Clean raw exception prefix
        raw_plain = "AuthenticationError: OpenAIException - Incorrect API key provided."
        self.assertEqual(format_friendly_error(raw_plain), "Incorrect API key provided.")

        # 4. None / empty
        self.assertEqual(format_friendly_error(None), "Unknown error")

    def test_parse_llm_json_response_prose_wrapped(self):
        raw_prose = 'Here is the extracted JSON:\n{"genes": [{"gene_symbols": ["GmCIF1"], "scientific_name": "Glycine max"}]}\nHope that helps!'
        res = parse_llm_json_response(raw_prose)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])

        raw_prose_fence = 'Sure:\n```json\n[{"gene_symbols": ["GmRIN1"]}]\n```\nLet me know if you need more.'
        res2 = parse_llm_json_response(raw_prose_fence)
        self.assertEqual(len(res2), 1)
        self.assertEqual(res2[0]["gene_symbols"], ["GmRIN1"])

    def test_prepare_full_text_excerpt_strips_references_and_preserves_methods(self):
        body = "Results section discussing GmCIF1 function in detail. " * 20
        refs = "\nReferences\n1. Author A (2020) Paper.\n" * 10
        methods = "\nMethods\nTransgenic soybean lines were generated.\n"
        tail = "\nAcknowledgements\nWe thank the lab.\n"
        doc = body + refs + methods + tail
        excerpt = prepare_full_text_excerpt(doc, max_chars=50000)
        self.assertIn("Results section discussing GmCIF1", excerpt)
        self.assertIn("Transgenic soybean lines were generated.", excerpt)
        self.assertNotIn("1. Author A (2020) Paper.", excerpt)
        self.assertNotIn("We thank the lab.", excerpt)

    def test_prepare_full_text_excerpt_preserves_head_and_tail_when_over_limit(self):
        head_part = "HEAD_MARKER " + ("alpha " * 300)
        mid_part = "\n" + ("middle " * 400) + "\n"
        tail_part = ("omega " * 200) + " TAIL_MARKER"
        excerpt = prepare_full_text_excerpt(head_part + mid_part + tail_part, max_chars=1200)
        self.assertLessEqual(len(excerpt), 1200)
        self.assertIn("HEAD_MARKER", excerpt)
        self.assertIn("TAIL_MARKER", excerpt)
        self.assertIn("middle section truncated", excerpt)

    @patch("gfr_curator.llm.litellm.completion")
    def test_query_llm_json_repair_retry(self, mock_completion):
        bad_resp = MagicMock(choices=[MagicMock(message=MagicMock(content="Not valid json at all"))])
        good_resp = MagicMock(choices=[MagicMock(message=MagicMock(content='{"genes": [{"gene_symbols": ["GmCIF1"]}]}'))])
        mock_completion.side_effect = [bad_resp, good_resp]

        res = query_llm("abstract text", api_key="test-key", model="gpt-4o", timeout=180)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])
        self.assertEqual(mock_completion.call_count, 2)
        second_kwargs = mock_completion.call_args_list[1][1]
        self.assertEqual(second_kwargs["timeout"], 180)
        self.assertEqual(len(second_kwargs["messages"]), 3)
        self.assertIn("could not be parsed as valid JSON", second_kwargs["messages"][2]["content"])

    @patch("gfr_curator.llm.litellm.completion")
    def test_query_llm_timeout_from_env(self, mock_completion):
        mock_completion.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content='{"genes": [{"gene_symbols": ["GmCIF1"]}]}'))]
        )
        with patch.dict(os.environ, {"GFR_LLM_TIMEOUT": "420"}, clear=False):
            query_llm("abstract text", api_key="test-key", model="gpt-4o")
        self.assertEqual(mock_completion.call_args[1]["timeout"], 420)

    def _ok_response(self):
        return MagicMock(choices=[MagicMock(message=MagicMock(content='{"genes": [{"gene_symbols": ["GmCIF1"]}]}'))])

    @patch("gfr_curator.llm.time.sleep")
    @patch("gfr_curator.llm.litellm.completion")
    def test_transient_errors_retried_without_using_json_repair(self, mock_completion, mock_sleep):
        import litellm
        mock_completion.side_effect = [
            litellm.ServiceUnavailableError(message="overloaded", llm_provider="openai", model="gpt-4o"),
            litellm.RateLimitError(message="slow down", llm_provider="openai", model="gpt-4o"),
            MagicMock(choices=[MagicMock(message=MagicMock(content="not json"))]),
            self._ok_response(),
        ]
        res = query_llm("abstract text", api_key="k", model="gpt-4o")
        self.assertEqual(res[0]["gene_symbols"], ["GmCIF1"])
        self.assertEqual(mock_completion.call_count, 4)
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [2.0, 4.0])
        # The repair request still happened after the outage
        self.assertIn("could not be parsed", mock_completion.call_args_list[3][1]["messages"][-1]["content"])

    @patch("gfr_curator.llm.time.sleep")
    @patch("gfr_curator.llm.litellm.completion")
    def test_auth_errors_and_timeouts_are_not_retried(self, mock_completion, mock_sleep):
        import litellm
        from gfr_curator.errors import LLMError
        for err, hint_word in [
            (litellm.AuthenticationError(message="bad key", llm_provider="openai", model="gpt-4o"), "--configure"),
            (litellm.Timeout(message="timed out", model="gpt-4o", llm_provider="openai"), "--llm-timeout"),
        ]:
            mock_completion.reset_mock()
            mock_completion.side_effect = err
            with self.assertRaises(LLMError) as cm:
                query_llm("abstract text", api_key="k", model="gpt-4o")
            self.assertEqual(mock_completion.call_count, 1)
            self.assertIn(hint_word, cm.exception.hint)
        mock_sleep.assert_not_called()

    @patch("gfr_curator.llm.time.sleep")
    @patch("gfr_curator.llm.litellm.completion")
    def test_retry_count_from_env_then_raises(self, mock_completion, mock_sleep):
        import litellm
        from gfr_curator.errors import LLMError
        mock_completion.side_effect = litellm.InternalServerError(message="boom", llm_provider="openai", model="gpt-4o")
        with patch.dict(os.environ, {"GFR_LLM_RETRIES": "1"}):
            with self.assertRaises(LLMError):
                query_llm("abstract text", api_key="k", model="gpt-4o")
        self.assertEqual(mock_completion.call_count, 2)

    @patch("gfr_curator.llm.litellm.completion")
    def test_unrepairable_json_raises_llm_error(self, mock_completion):
        from gfr_curator.errors import LLMError
        mock_completion.return_value = MagicMock(choices=[MagicMock(message=MagicMock(content="still not json"))])
        with self.assertRaises(LLMError) as cm:
            query_llm("abstract text", api_key="k", model="gpt-4o")
        self.assertIn("did not return usable JSON", str(cm.exception))
        self.assertEqual(mock_completion.call_count, 2)

    def test_no_model_configured_raises(self):
        from gfr_curator.errors import LLMError
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(LLMError):
                query_llm("abstract text", api_key="k", model=None)

    def test_resolve_api_key_no_cross_provider_leak(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "gem-key", "OPENROUTER_API_KEY": "or-key"}, clear=True):
            self.assertIsNone(resolve_api_key("gpt-4o"))
            self.assertEqual(resolve_api_key("gemini/gemini-2.5-flash"), "gem-key")
            self.assertEqual(resolve_api_key("openrouter/openai/gpt-4o"), "or-key")
            self.assertIsNotNone(resolve_api_key(None))

if __name__ == "__main__":
    unittest.main()
