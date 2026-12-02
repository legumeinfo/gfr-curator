import unittest
from gfr_curator.curator import format_rich_text
from gfr_curator.paper import PaperMeta
from gfr_curator.yaml_generator import (
    resolve_filename,
    build_yaml_document,
    strip_html_tags,
    normalize_gene_symbols,
    truncate_phenotype_synopsis,
)

class TestGFRCurator(unittest.TestCase):
    def test_format_rich_text_italics_and_bold(self):
        text = "Characterization in soybean (<i>Glycine max</i>) and <em>Lotus</em> with <b>strong</b> phenotypes"
        result = format_rich_text(text)
        self.assertEqual(result, "Characterization in soybean ([italic]Glycine max[/italic]) and [italic]Lotus[/italic] with [bold]strong[/bold] phenotypes")

    def test_format_rich_text_jats_xml(self):
        text = "Studies in <jats:italic>Medicago truncatula</jats:italic> and &lt;i&gt;Phaseolus vulgaris&lt;/i&gt;"
        result = format_rich_text(text)
        self.assertEqual(result, "Studies in [italic]Medicago truncatula[/italic] and [italic]Phaseolus vulgaris[/italic]")

    def test_strip_html_tags(self):
        raw = "Soybean (<i>Glycine max</i>) with <jats:italic>GmCIF1</jats:italic> & <b>mutations</b>"
        cleaned = strip_html_tags(raw)
        self.assertEqual(cleaned, "Soybean (Glycine max) with GmCIF1 & mutations")

    def test_resolve_filename_two_authors(self):
        meta = PaperMeta(authors=["Tang", "Su", "Han"], year=2017)
        self.assertEqual(resolve_filename({}, meta, "glyma"), "glyma.Tang_Su_2017.yml")

    def test_resolve_filename_single_author(self):
        meta = PaperMeta(authors=["Smith"], year="2024")
        self.assertEqual(resolve_filename({}, meta, "glyma"), "glyma.Smith_2024.yml")

    def test_resolve_filename_multiword_surname(self):
        meta = PaperMeta(authors=["van der Berg", "Montes-Luz"], year=2022)
        self.assertEqual(resolve_filename({}, meta, "glyma"), "glyma.vanderBerg_Montes-Luz_2022.yml")

    def test_resolve_filename_missing_metadata(self):
        self.assertEqual(resolve_filename({}, PaperMeta(), "glyma"), "glyma.Author_YEAR.yml")

    def test_unresolved_ids_schema_compliance(self):
        from gfr_curator.validator import validate_yaml_string
        extracted = {
            "scientific_name": "Vigna radiata",
            "gene_symbols": ["VrTIFY6B"],
            "gene_symbol_long": "TIFY domain-containing protein 6B",
            "gene_model_pub_name": None,
            "confidence": 4,
            "comments": ["Promoter insertion regulates flavonoid content."],
            "phenotype_synopsis": "Promoter insertion regulates flavonoid content.",
        }
        paper_meta = PaperMeta(
            authors=["Chen", "Xing", "Li"],
            doi="10.1038/s41588-026-02644-5",
            pmid=42432247,
            year=2026,
        )
        resolved_traits = [
            {"entity_name": "flavonoid content", "entity": "TO:0000290"}
        ]
        gensp = "vigra"
        yaml_content = build_yaml_document(extracted, paper_meta, resolved_traits, gensp)
        self.assertIn('gene_model_pub_name: "~"', yaml_content)
        self.assertIn('gene_model_full_id: vigra.TODO.TODO.VrTIFY6B', yaml_content)
        is_valid, results = validate_yaml_string(yaml_content)
        self.assertTrue(is_valid, f"Validation failed: {results}")

    def test_gfr_curator_debug_flag(self):
        from gfr_curator.curator import GFRCurator
        curator = GFRCurator("10.1234/example", debug=True)
        self.assertTrue(curator.debug)
        curator_default = GFRCurator("10.1234/example")
        self.assertFalse(curator_default.debug)

    def test_gfr_curator_debug_helpers_call(self):
        from gfr_curator.curator import GFRCurator
        curator = GFRCurator("10.1234/example", debug=True)
        # Should not raise exception
        curator._debug_msg("Testing debug message")
        curator._debug_panel("Testing debug content", "Debug: Unit Test")

    def test_gfr_curator_pdf_path_initialization(self):
        import os
        from gfr_curator.curator import GFRCurator
        curator = GFRCurator("10.1234/example", pdf_path="paper.pdf")
        self.assertEqual(curator.pdf_path, os.path.abspath("paper.pdf"))

    def test_gfr_curator_pdf_skips_mcp_read_paper(self):
        from unittest.mock import patch, MagicMock
        from gfr_curator.curator import GFRCurator

        curator = GFRCurator("10.1234/example", pdf_path="paper.pdf", use_mcp=True)

        with patch("os.path.isfile", return_value=True), \
             patch("gfr_curator.curator.extract_text_from_pdf", return_value="Local PDF paper text") as mock_extract, \
             patch("gfr_curator.curator.LegumistaMCPClient") as mock_mcp_cls, \
             patch("gfr_curator.curator.fetch_ncbi_metadata", return_value=PaperMeta(
                 title="Sample Paper", authors=["Author"], year=2024, pmid="123", doi="10.1234/example", abstract="Abstract text"
             )), \
             patch("gfr_curator.curator.query_llm", return_value=[]) as mock_query_llm:

            mock_mcp_instance = MagicMock()
            mock_mcp_instance.is_healthy.return_value = True
            mock_mcp_cls.return_value = mock_mcp_instance

            curator.execute()

            mock_extract.assert_called_once_with(curator.pdf_path)
            # read_paper should NEVER be called when a local PDF is provided
            mock_mcp_instance.read_paper.assert_not_called()
            # query_llm should be called with full_text="Local PDF paper text"
            self.assertEqual(mock_query_llm.call_args[1].get("full_text"), "Local PDF paper text")

    def _run_pdf_doi_detection(self, doi, detected):
        from unittest.mock import patch
        from gfr_curator.curator import GFRCurator

        curator = GFRCurator(doi, pdf_path="paper.pdf", use_mcp=False)
        with patch("os.path.isfile", return_value=True), \
             patch("gfr_curator.curator.extract_doi_from_pdf", return_value=detected), \
             patch("gfr_curator.curator.extract_text_from_pdf", return_value="text"), \
             patch("gfr_curator.curator.fetch_ncbi_metadata", return_value=PaperMeta(
                 title="T", authors=["A"], year=2024, pmid="1", doi="x", abstract="abs"
             )), \
             patch("gfr_curator.curator.query_llm", return_value=[]), \
             patch("gfr_curator.curator.console.print") as mock_print:
            curator.execute()
        printed = " ".join(str(c.args[0]) for c in mock_print.call_args_list if c.args)
        return curator, printed

    def test_pdf_doi_detected_when_not_provided(self):
        curator, printed = self._run_pdf_doi_detection(None, "10.1038/detected")
        self.assertEqual(curator.doi, "10.1038/detected")
        self.assertIn("Detected DOI from PDF", printed)
        self.assertIn("10.1038/detected", printed)

    def test_pdf_doi_printed_and_mismatch_warned_when_provided(self):
        curator, printed = self._run_pdf_doi_detection("10.1234/provided", "10.1038/detected")
        self.assertEqual(curator.doi, "10.1234/provided")
        self.assertIn("10.1038/detected", printed)
        self.assertIn("differs from the DOI detected", printed)

    def test_detected_doi_warns_when_title_not_in_pdf(self):
        from unittest.mock import patch
        from gfr_curator.curator import GFRCurator
        curator = GFRCurator(None, pdf_path="paper.pdf", use_mcp=False)
        with patch("os.path.isfile", return_value=True), \
             patch("gfr_curator.curator.extract_doi_from_pdf", return_value="10.1111/cited.123"), \
             patch("gfr_curator.curator.extract_text_from_pdf", return_value="Seed weight control by GmCIF1 in soybean ..."), \
             patch("gfr_curator.curator.fetch_ncbi_metadata", return_value=PaperMeta(
                 title="Genome assembly of chickpea reveals ancient duplications", authors=["A"], year=2020, abstract="abs")), \
             patch("gfr_curator.curator.query_llm", return_value=[]), \
             patch("gfr_curator.curator.console.print") as mock_print:
            curator.execute()
        printed = " ".join(str(c.args[0]) for c in mock_print.call_args_list if c.args)
        self.assertIn("was not found in the PDF", printed)

    def test_provided_doi_skips_title_check(self):
        curator, printed = self._run_pdf_doi_detection("10.1234/provided", "10.1234/provided")
        self.assertNotIn("was not found in the PDF", printed)

    def test_pdf_doi_match_is_case_insensitive(self):
        curator, printed = self._run_pdf_doi_detection("10.1038/S41588-026-02577-Z", "10.1038/s41588-026-02577-z")
        self.assertNotIn("differs from the DOI detected", printed)

    def test_pdf_without_doi_and_none_provided_raises(self):
        from gfr_curator.errors import CurationError
        with self.assertRaises(CurationError) as cm:
            self._run_pdf_doi_detection(None, None)
        self.assertIn("Could not detect a DOI", str(cm.exception))

    def test_normalize_gene_symbols(self):
        self.assertEqual(
            normalize_gene_symbols(["RIN1", "rj2", "GmPR08-Bet VI", "gmCIF1", "RIN1"], "Glycine max"),
            ["GmRIN1", "Gmrj2", "GmPR08-Bet_VI", "GmCIF1"],
        )
        self.assertEqual(normalize_gene_symbols([], "Glycine max"), ["GmUnknown"])
        self.assertEqual(normalize_gene_symbols(["none", ""], "Arachis hypogaea"), ["AhUnknown"])
        self.assertEqual(normalize_gene_symbols(["VrTIFY6B"], "Vigna radiata"), ["VrTIFY6B"])

    def test_truncate_phenotype_synopsis_cap_and_none(self):
        long_text = (
            "CRISPR knockout increased seed protein content significantly across three field trials. "
            * 10
        )
        capped = truncate_phenotype_synopsis(long_text, max_len=500)
        self.assertLessEqual(len(capped), 500)
        self.assertTrue(capped.endswith("."))
        self.assertEqual(truncate_phenotype_synopsis("none"), "Characterized in publication")
        self.assertEqual(truncate_phenotype_synopsis(""), "Characterized in publication")

    def test_build_yaml_document_special_chars_and_schema_compliance(self):
        import yaml
        from gfr_curator.validator import validate_yaml_string

        extracted = {
            "scientific_name": "Glycine max (L.) Merr.",
            "classical_locus": "none",
            "gene_symbols": ["RIN1", "GmGA20ox a", "RIN1"],
            "gene_symbol_long": "reduced internode 1: regulator [isoform #1]",
            "gene_model_pub_name": None,
            "confidence": 5,
            "comments": ['Binds "E-box" motif: regulates expression\nacross tissues.'],
            "phenotype_synopsis": "Long phenotype description. " * 30,
        }
        paper_meta = PaperMeta(
            authors=["Li", "Sun", "Wang"],
            doi="10.1038/s41467-023-42991-z",
            pmid="38040709",
            year=2023,
        )
        resolved_traits = [
            {"entity_name": "stem internode: morphology", "entity": "TO:0000756"},
            {"entity_name": "invalid id term", "entity": None},
        ]
        yaml_content = build_yaml_document(extracted, paper_meta, resolved_traits, "glyma")
        parsed = list(yaml.safe_load_all(yaml_content))[0]
        self.assertEqual(parsed["scientific_name"], "Glycine max")
        self.assertNotIn("classical_locus", parsed)
        self.assertEqual(parsed["gene_symbols"], ["GmRIN1", "GmGA20ox_a"])
        self.assertEqual(parsed["gene_symbol_long"], "reduced internode 1: regulator [isoform #1]")
        self.assertLessEqual(len(parsed["phenotype_synopsis"]), 500)
        self.assertEqual(parsed["traits"][1]["entity"], "TODO:0000000")

        is_valid, results = validate_yaml_string(yaml_content)
        self.assertTrue(is_valid, f"Validation failed: {results}")

if __name__ == "__main__":
    unittest.main()

