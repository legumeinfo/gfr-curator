import json
import unittest
from unittest.mock import MagicMock, patch
from gfr_curator.apis.ols import lookup_ontology_term, clear_ontology_cache


class TestOLS(unittest.TestCase):
    def setUp(self):
        clear_ontology_cache()

    def _mock_urlopen(self, docs):
        payload = json.dumps({"response": {"docs": docs}}).encode("utf-8")
        mock_resp = MagicMock()
        mock_resp.read.return_value = payload
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    @patch("urllib.request.urlopen")
    def test_skips_obsolete_and_invalid_obo_ids(self, mock_urlopen):
        mock_urlopen.return_value = self._mock_urlopen([
            {"label": "obsolete seed weight", "obo_id": "TO:0000181", "is_obsolete": True},
            {"label": "missing obo id", "obo_id": None},
            {"label": "bad obo format", "obo_id": "NCBITaxon:3847"},
            {"label": "none term", "obo_id": "TO:0000999"},
            {"label": "seed weight", "obo_id": "TO:0000181"},
        ])
        res = lookup_ontology_term("seed weight")
        self.assertEqual(res, {"entity_name": "seed weight", "entity": "TO:0000181"})

    @patch("urllib.request.urlopen")
    def test_falls_back_to_todo_when_no_valid_match(self, mock_urlopen):
        mock_urlopen.return_value = self._mock_urlopen([
            {"label": None, "obo_id": "TO:0000181"},
            {"label": "bad", "obo_id": "INVALID"},
        ])
        res = lookup_ontology_term("unknown trait")
        self.assertEqual(res, {"entity_name": "unknown trait", "entity": "TODO:0000000"})


    @patch("urllib.request.urlopen")
    def test_repeated_keywords_are_looked_up_once(self, mock_urlopen):
        mock_urlopen.return_value = self._mock_urlopen([{"label": "seed weight", "obo_id": "TO:0000181"}])
        first = lookup_ontology_term("seed weight")
        first["entity_name"] = "mutated by caller"
        second = lookup_ontology_term("  Seed   Weight ")
        self.assertEqual(second, {"entity_name": "seed weight", "entity": "TO:0000181"})
        self.assertEqual(mock_urlopen.call_count, 1)

    @patch("urllib.request.urlopen")
    def test_failures_are_not_cached(self, mock_urlopen):
        mock_urlopen.side_effect = [ValueError("bad response"), self._mock_urlopen([{"label": "seed weight", "obo_id": "TO:0000181"}])]
        self.assertEqual(lookup_ontology_term("seed weight")["entity"], "TODO:0000000")
        self.assertEqual(lookup_ontology_term("seed weight")["entity"], "TO:0000181")


if __name__ == "__main__":
    unittest.main()
