import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from gfr_curator.curator import GFRCurator, unique_output_path


def _curator(mcp_records=None):
    curator = GFRCurator("10.1/x", use_mcp=False)
    if mcp_records is not None:
        curator.mcp_client = MagicMock()
        curator.mcp_client.mine_gene_symbol.return_value = mcp_records
    return curator


@patch("gfr_curator.curator.resolve_lis_identifier", return_value=None)
@patch("gfr_curator.curator.resolve_gene_name_intermine", return_value=None)
@patch("gfr_curator.curator.resolve_symbol_intermine", return_value=None)
class TestResolveGeneId(unittest.TestCase):
    def test_soybean_a2_name_gets_unverified_default(self, *_):
        extracted = {"gene_model_pub_name": "Glyma.17G036300"}
        res = _curator()._resolve_gene_id(extracted, "GmCIF1", "Glycine max", "glyma")
        self.assertEqual(res.lis_gene_id, "glyma.Wm82.gnm4.ann1.Glyma.17G036300")
        self.assertTrue(res.guessed)
        self.assertFalse(res.resolved)

    def test_soybean_a1_name_gets_placeholder(self, *_):
        extracted = {"gene_model_pub_name": "Glyma02g17170"}
        res = _curator()._resolve_gene_id(extracted, "GmX", "Glycine max", "glyma")
        self.assertEqual(res.lis_gene_id, "glyma.TODO.TODO.Glyma02g17170")
        self.assertFalse(res.resolved)
        self.assertIsNone(res.source)

    def test_database_hit_is_resolved(self, _sym, mock_name, _gql):
        mock_name.return_value = "glyma.Wm82.gnm4.ann1.Glyma.17G036300"
        res = _curator()._resolve_gene_id({"gene_model_pub_name": "Glyma.17G036300"}, "GmCIF1", "Glycine max", "glyma")
        self.assertTrue(res.resolved)
        self.assertEqual(res.source, "model-name")

    @patch("gfr_curator.curator.search_gene_model_by_symbol", return_value="Glyma.01G000100")
    def test_ncbi_does_not_override_mcp_id(self, mock_ncbi, *_):
        # MCP returns a full ID but no published model name
        curator = _curator([{"gene_model_full_id": "glyma.Wm82.gnm4.ann1.Glyma.17G036300", "gene_model_pub_name": None}])
        res = curator._resolve_gene_id({}, "GmCIF1", "Glycine max", "glyma")
        self.assertEqual(res.lis_gene_id, "glyma.Wm82.gnm4.ann1.Glyma.17G036300")
        mock_ncbi.assert_not_called()

    def test_mcp_prefers_record_for_current_doi(self, *_):
        curator = _curator([
            {"gene_model_full_id": "other.id", "doi": "10.9/other"},
            {"gene_model_full_id": "match.id", "doi": "10.1/X"},
        ])
        res = curator._resolve_gene_id({}, "GmCIF1", "Glycine max", "glyma")
        self.assertEqual(res.lis_gene_id, "match.id")


class TestUniqueOutputPath(unittest.TestCase):
    def test_adds_numeric_suffix_when_file_exists(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "glyma.Tang_Su_2017.yml")
            self.assertEqual(unique_output_path(path), path)
            open(path, "w").close()
            self.assertEqual(unique_output_path(path), os.path.join(d, "glyma.Tang_Su_2017-2.yml"))
            open(os.path.join(d, "glyma.Tang_Su_2017-2.yml"), "w").close()
            self.assertEqual(unique_output_path(path), os.path.join(d, "glyma.Tang_Su_2017-3.yml"))

    def test_write_output_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "glyma.Tang_2017.yml")
            with open(path, "w") as f:
                f.write("hand-edited\n")
            with patch("gfr_curator.curator.validate_yaml_file", return_value=(True, [])), \
                 patch("gfr_curator.curator.console.print"):
                written = GFRCurator("10.1/x")._write_output(path, "---\nnew: draft\n")
            self.assertEqual(written, os.path.join(d, "glyma.Tang_2017-2.yml"))
            with open(path) as f:
                self.assertEqual(f.read(), "hand-edited\n")


if __name__ == "__main__":
    unittest.main()
