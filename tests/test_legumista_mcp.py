import unittest
from unittest.mock import patch, MagicMock
from gfr_curator.apis.legumista_mcp import LegumistaMCPClient

class TestLegumistaMCP(unittest.TestCase):
    def setUp(self):
        self.client = LegumistaMCPClient(base_url="https://mcp.test.org")

    @patch('urllib.request.urlopen')
    def test_ensure_initialized_success(self, mock_urlopen):
        # Mock initialize response
        resp1 = MagicMock()
        resp1.headers.get.return_value = "test-session-123"

        # Mock notifications/initialized response
        resp2 = MagicMock()
        resp2.read.return_value = b''

        cm1 = MagicMock()
        cm1.__enter__.return_value = resp1
        cm2 = MagicMock()
        cm2.__enter__.return_value = resp2

        mock_urlopen.side_effect = [cm1, cm2]

        healthy = self.client.is_healthy()
        self.assertTrue(healthy)
        self.assertEqual(self.client.session_id, "test-session-123")
        self.assertTrue(self.client._initialized)

    @patch('urllib.request.urlopen')
    def test_call_tool_sse(self, mock_urlopen):
        self.client._initialized = True
        self.client.session_id = "test-session-123"

        resp = MagicMock()
        resp.read.return_value = b'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"hello"}]}}\n\n'
        
        cm = MagicMock()
        cm.__enter__.return_value = resp
        mock_urlopen.return_value = cm

        res = self.client.call_tool("test_tool", {"arg": "val"})
        self.assertIn("content", res)
        self.assertEqual(res["content"][0]["text"], "hello")

    @patch.object(LegumistaMCPClient, 'call_tool')
    def test_mine_gene_symbol_parsing(self, mock_call):
        sample_output = """Gene symbol — GmCIF1 [source: curated LIS catalog, NOT a mine query]
1 curated record(s)
  species | gene | doi | synopsis
  glyma | glyma.Wm82.gnm4.ann1.Glyma.17G036300 | 10.1093/jxb/erw425 | Seed development inhibitor

Gene symbol in Glycine max — GmCIF1 [mines: legumemine, glycinemine]
1 row(s)
  Symbol | Symbol Long | Name | Identifier | Synopsis | DOI | in
  GmCIF1 | Cell Wall Inhibitor of β-Fructosidase 1 | Glyma.17G036300 | glyma.Wm82.gnm4.ann1.Glyma.17G036300 | Seed development inhibitor | 10.1093/jxb/erw425 | both
"""
        mock_call.return_value = {
            "content": [{"type": "text", "text": sample_output}]
        }

        records = self.client.mine_gene_symbol("GmCIF1", taxon="Glycine max")
        self.assertGreaterEqual(len(records), 1)
        found_pub_name = any(r.get("gene_model_pub_name") == "Glyma.17G036300" for r in records)
        self.assertTrue(found_pub_name)

    @patch.object(LegumistaMCPClient, 'call_tool')
    def test_openalex_by_doi_parsing(self, mock_call):
        sample_text = """[1] Suppression of extracellular invertase inhibitor gene expression (2016)
    doi:10.1093/jxb/erw425 | pmid:28204559 | Journal of Experimental Botany | cited-by:65 | src:openalex
    authors: Xiaofei Tang, Tao Su, Mei Han
Cell wall invertase plays multiple functions in plant growth.
"""
        mock_call.return_value = {
            "content": [{"type": "text", "text": sample_text}]
        }

        meta = self.client.openalex_by_doi("10.1093/jxb/erw425")
        self.assertIsNotNone(meta)
        self.assertEqual(meta["title"], "Suppression of extracellular invertase inhibitor gene expression")
        self.assertEqual(meta["year"], "2016")
        self.assertEqual(meta["pmid"], "28204559")
        self.assertIn("Tang", meta["authors"])

    @patch.object(LegumistaMCPClient, 'call_tool')
    def test_verify_ids(self, mock_call):
        mock_call.return_value = {
            "content": [{"type": "text", "text": "verify_ids — 2 identifier(s): 2 FOUND\nDOI 10.1093/jxb/erw425 — FOUND\ngene glyma.Wm82.gnm4.ann1.Glyma.17G036300 — FOUND"}]
        }
        res = self.client.verify_ids("test")
        self.assertIn("2 FOUND", res)

    @patch.object(LegumistaMCPClient, 'call_tool')
    def test_read_paper_pagination(self, mock_call):
        chunk1 = "[pages 1–3 of 10]\nPage 1 intro\n[stopped before page 4 to stay under 20,000 characters — continue with start_page=4]"
        chunk2 = "[pages 4–6 of 10]\nPage 4 results\n[stopped before page 7 to stay under 20,000 characters — continue with start_page=7]"
        chunk3 = "[pages 7–10 of 10]\nPage 7 discussion"
        mock_call.side_effect = [
            {"content": [{"type": "text", "text": chunk1}]},
            {"content": [{"type": "text", "text": chunk2}]},
            {"content": [{"type": "text", "text": chunk3}]}
        ]

        text = self.client.read_paper("10.1038/sample-doi")
        self.assertIsNotNone(text)
        self.assertIn("Page 1 intro", text)
        self.assertIn("Page 4 results", text)
        self.assertIn("Page 7 discussion", text)
        self.assertEqual(mock_call.call_count, 3)

    @patch.object(LegumistaMCPClient, 'call_tool')
    def test_read_paper_not_available(self, mock_call):
        mock_call.return_value = {
            "content": [{"type": "text", "text": "No open-access PDF is listed for this DOI."}]
        }
        text = self.client.read_paper("10.1038/closed-access")
        self.assertIsNone(text)

    @patch.object(LegumistaMCPClient, 'call_tool', side_effect=RuntimeError("HTTP Error 504"))
    def test_mine_gene_symbol_failure_returns_empty(self, mock_call):
        self.assertEqual(self.client.mine_gene_symbol("GmCIF1", taxon="Glycine max"), [])

    @patch.object(LegumistaMCPClient, 'call_tool')
    def test_openalex_multiword_surnames_and_truncation(self, mock_call):
        sample_text = """[1] A title (2020)
    doi:10.1/x | pmid:1 | J | src:openalex
    authors: Jan van der Berg, Maria da Silva, Tao Su (+12 more)
Abstract text.
"""
        mock_call.return_value = {"content": [{"type": "text", "text": sample_text}]}
        meta = self.client.openalex_by_doi("10.1/x")
        self.assertEqual(meta["authors"], ["van der Berg", "da Silva", "Su"])

    @patch.object(LegumistaMCPClient, 'call_tool')
    def test_read_paper_keeps_text_mentioning_failed(self, mock_call):
        body = "[pages 1–3 of 3]\nTitle of the paper\n" + "Intro text. " * 50 + "Germination failed: seeds did not sprout. " + "More. " * 50
        mock_call.return_value = {"content": [{"type": "text", "text": body}]}
        self.assertEqual(self.client.read_paper("10.1/x"), body)

    def test_read_paper_error_detection(self):
        from gfr_curator.apis.legumista_mcp import _is_read_paper_error
        self.assertTrue(_is_read_paper_error("error: DOI not found"))
        self.assertTrue(_is_read_paper_error("PDF fetch failed: 403 Forbidden"))
        self.assertTrue(_is_read_paper_error("No open-access PDF is listed for this DOI."))
        self.assertTrue(_is_read_paper_error("Full text not available. Read the abstract instead."))
        self.assertFalse(_is_read_paper_error("Paper title\n" + "x " * 200 + "the assay failed: no signal"))

    def test_call_tool_reconnects_once_after_session_expiry(self):
        import io
        import urllib.error
        from email.message import Message
        client = LegumistaMCPClient("http://mcp.test")
        client._initialized, client.session_id = True, "old-session"
        expired = urllib.error.HTTPError("http://mcp.test/", 404, "Not Found", Message(), io.BytesIO(b"Session not found"))
        ok = MagicMock()
        ok.read.return_value = b'event: message\ndata: {"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"ok"}]}}'
        ok.__enter__.return_value = ok

        def reinit():
            client._initialized, client.session_id = True, "new-session"
            return True

        with patch("urllib.request.urlopen", side_effect=[expired, ok]) as mock_urlopen, \
             patch.object(client, "_ensure_initialized", side_effect=reinit) as mock_init:
            res = client.call_tool("verify_ids", {"text": "x"})
        self.assertEqual(res["content"][0]["text"], "ok")
        mock_init.assert_called_once()
        self.assertEqual(mock_urlopen.call_args_list[1].args[0].get_header("Mcp-session-id"), "new-session")

    def test_call_tool_gives_up_after_second_expiry(self):
        import io
        import urllib.error
        from email.message import Message
        client = LegumistaMCPClient("http://mcp.test")
        client._initialized = True

        def expired(*a, **k):
            raise urllib.error.HTTPError("http://mcp.test/", 400, "Bad", Message(), io.BytesIO(b"bad session"))

        def reinit():
            client._initialized = True
            return True

        with patch("urllib.request.urlopen", side_effect=expired) as mock_urlopen, \
             patch.object(client, "_ensure_initialized", side_effect=reinit):
            with self.assertRaises(RuntimeError):
                client.call_tool("verify_ids", {"text": "x"})
        self.assertEqual(mock_urlopen.call_count, 2)

if __name__ == '__main__':
    unittest.main()
