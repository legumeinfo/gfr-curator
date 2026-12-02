import os
import unittest
from unittest.mock import patch, MagicMock
from gfr_curator.pdf_extractor import extract_text_from_pdf, extract_doi_from_pdf

class TestPdfExtractor(unittest.TestCase):
    def test_extract_text_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            extract_text_from_pdf("nonexistent_test_file_12345.pdf")

    @patch("shutil.which", return_value=None)
    @patch("pypdf.PdfReader")
    def test_extract_text_pypdf(self, mock_reader_cls, mock_which):
        mock_reader = MagicMock()
        page1 = MagicMock()
        page1.extract_text.return_value = "Page 1 content on legumes"
        page2 = MagicMock()
        page2.extract_text.return_value = "Page 2 content on genes"
        mock_reader.pages = [page1, page2]
        mock_reader_cls.return_value = mock_reader

        with patch("os.path.isfile", return_value=True):
            text = extract_text_from_pdf("fake.pdf")
            self.assertIn("Page 1 content on legumes", text)
            self.assertIn("Page 2 content on genes", text)

    @patch("shutil.which", return_value="/usr/bin/pdftotext")
    @patch("subprocess.run")
    def test_extract_text_pdftotext(self, mock_subprocess_run, mock_which):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "A" * 100  # More than 50 chars
        mock_subprocess_run.return_value = mock_result

        with patch("os.path.isfile", return_value=True):
            text = extract_text_from_pdf("fake.pdf")
            self.assertEqual(text, "A" * 100)
            mock_subprocess_run.assert_called_once()

    def test_extract_doi_from_pdf_nonexistent_returns_none(self):
        result = extract_doi_from_pdf("nonexistent_test_file_12345.pdf")
        self.assertIsNone(result)

    @patch("shutil.which", return_value="/usr/bin/pdftotext")
    @patch("subprocess.run")
    def test_extract_doi_regex_formats(self, mock_subprocess_run, mock_which):
        sample_texts = [
            ("https://doi.org/10.1038/s41588-026-02577-z", "10.1038/s41588-026-02577-z"),
            ("doi: 10.1093/jxb/erw425.", "10.1093/jxb/erw425"),
            ("DOI:10.1111/tpj.15342;", "10.1111/tpj.15342"),
        ]
        with patch("os.path.isfile", return_value=True):
            for raw_text, expected_doi in sample_texts:
                mock_result = MagicMock()
                mock_result.returncode = 0
                mock_result.stdout = f"Header info\n{raw_text}\nRest of publication..."
                mock_subprocess_run.return_value = mock_result

                detected = extract_doi_from_pdf("fake.pdf")
                self.assertEqual(detected, expected_doi)

    def test_real_pdf_if_present(self):
        # If the local sample PDF exists in the working directory, test it directly
        local_pdf = "41588_2026_Article_2577.pdf"
        if os.path.isfile(local_pdf):
            doi = extract_doi_from_pdf(local_pdf)
            self.assertEqual(doi, "10.1038/s41588-026-02577-z")
            text = extract_text_from_pdf(local_pdf)
            self.assertGreater(len(text), 1000)
            self.assertIn("peanut", text.lower())

    def test_find_article_doi_prefers_repeated_footer_doi(self):
        from gfr_curator.pdf_extractor import find_article_doi
        text = (
            "Plant Journal\nAs shown before (doi:10.1111/cited.123), seed size...\n"
            "Page 1 | https://doi.org/10.1093/jxb/erw425\n...\n"
            "Page 2 | https://doi.org/10.1093/jxb/erw425\n"
        )
        self.assertEqual(find_article_doi(text), "10.1093/jxb/erw425")

    def test_find_article_doi_ignores_reference_list(self):
        from gfr_curator.pdf_extractor import find_article_doi
        text = (
            "A short letter\nDOI: 10.1038/s41588-026-02577-z\nBody text.\n"
            "References\n1. Smith J. Nature (2020). doi:10.1038/ref-one\n2. Doe A. doi:10.1038/ref-one\n"
        )
        self.assertEqual(find_article_doi(text), "10.1038/s41588-026-02577-z")

    def test_find_article_doi_cleans_trailing_punctuation(self):
        from gfr_curator.pdf_extractor import find_article_doi
        self.assertEqual(find_article_doi("(see doi:10.1002/pld3.345)."), "10.1002/pld3.345")
        self.assertEqual(find_article_doi("doi:10.1002/(SICI)1097-0258(199808)17:15<1661"), "10.1002/(SICI)1097-0258(199808)17:15")
        self.assertIsNone(find_article_doi("no identifiers here"))

    @patch("shutil.which", return_value="/usr/bin/pdftotext")
    @patch("subprocess.run")
    def test_pdftotext_timeout_falls_back_to_pypdf(self, mock_run, mock_which):
        import subprocess
        from gfr_curator.pdf_extractor import extract_text_from_pdf, PDFTOTEXT_TIMEOUT
        mock_run.side_effect = subprocess.TimeoutExpired(cmd="pdftotext", timeout=PDFTOTEXT_TIMEOUT)
        with patch("os.path.isfile", return_value=True), \
             patch("gfr_curator.pdf_extractor._run_pypdf", return_value="Text from pypdf"):
            self.assertEqual(extract_text_from_pdf("slow.pdf"), "Text from pypdf")
        self.assertEqual(mock_run.call_args.kwargs["timeout"], PDFTOTEXT_TIMEOUT)

    def test_title_appears_in_text(self):
        from gfr_curator.pdf_extractor import title_appears_in_text
        pdf_text = "Journal of Experimental Botany\nSuppression of extracellular invertase inhibi-\ntor gene expression improves seed weight in soybean (Glycine max)"
        self.assertTrue(title_appears_in_text(
            "Suppression of extracellular invertase inhibitor gene expression improves seed weight in soybean (<i>Glycine max</i>)",
            pdf_text.replace("inhibi-\ntor", "inhibitor")))
        self.assertFalse(title_appears_in_text("Genome assembly of chickpea reveals ancient duplications", pdf_text))
        self.assertIsNone(title_appears_in_text("Short", pdf_text))
        # PDF ligatures (ﬁ) are normalized
        self.assertTrue(title_appears_in_text("Fine mapping of flowering genes", "Fine mapping of ﬂowering genes in soybean"))

if __name__ == "__main__":
    unittest.main()
