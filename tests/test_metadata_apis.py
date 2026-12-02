import io
import json
import unittest
import urllib.parse
from unittest.mock import patch

from gfr_curator.apis import crossref, ncbi

STRUCTURED_PUBMED_XML = b"""<?xml version="1.0"?>
<PubmedArticleSet><PubmedArticle><MedlineCitation><Article><Abstract>
<AbstractText Label="BACKGROUND">Soybean seed size matters.</AbstractText>
<AbstractText Label="RESULTS">GmX1 knockout <i>reduced</i> seed weight.</AbstractText>
<AbstractText Label="CONCLUSIONS">GmX1 controls seed size.</AbstractText>
</Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"""


def _response(body):
    resp = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    resp.__enter__ = lambda *a: resp
    resp.__exit__ = lambda *a: None
    return resp


class TestPubMedAbstract(unittest.TestCase):
    def test_structured_abstract_keeps_all_sections(self):
        abstract = ncbi.parse_pubmed_abstract(STRUCTURED_PUBMED_XML)
        self.assertIn("BACKGROUND: Soybean seed size matters.", abstract)
        self.assertIn("RESULTS: GmX1 knockout reduced seed weight.", abstract)
        self.assertIn("CONCLUSIONS: GmX1 controls seed size.", abstract)


class TestEuropePMC(unittest.TestCase):
    def test_doi_is_encoded_and_authors_parsed(self):
        doi = "10.1002/(SICI)1097-0258(19980815/30)17:15/16<1661::AID-SIM968>3.0.CO;2-2"
        epmc = {"resultList": {"result": [{
            "pmid": "123", "title": "T", "pubYear": "1998",
            "authorList": {"author": [{"lastName": "van der Berg"}, {"lastName": "Smith"}]},
        }]}}
        urls = []

        def fake_urlopen(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else req
            urls.append(url)
            return _response(epmc if "europepmc" in url else STRUCTURED_PUBMED_XML)

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            meta = ncbi.fetch_ncbi_metadata(doi)

        query = urllib.parse.parse_qs(urllib.parse.urlparse(urls[0]).query)["query"][0]
        self.assertEqual(query, f'DOI:"{doi}"')
        self.assertNotIn("<", urls[0])
        self.assertEqual(meta.authors, ["van der Berg", "Smith"])
        self.assertEqual(meta.year, 1998)
        self.assertIn("CONCLUSIONS", meta.abstract)

    def test_author_string_fallback(self):
        authors = ncbi._europepmc_authors({"authorString": "van der Berg A, Tang J, Su H."})
        self.assertEqual(authors, ["van der Berg", "Tang", "Su"])


class TestCrossref(unittest.TestCase):
    def test_year_prefers_publication_over_deposit_date(self):
        message = {
            "created": {"date-parts": [[2019, 5, 1]]},
            "issued": {"date-parts": [[2004]]},
            "published-online": {"date-parts": [[2003, 12, 1]]},
            "published-print": {"date-parts": [[2004, 2]]},
        }
        self.assertEqual(crossref.crossref_year(message), 2004)
        self.assertEqual(crossref.crossref_year({"created": {"date-parts": [[2019]]}, "issued": {"date-parts": [[2001]]}}), 2001)
        self.assertEqual(crossref.crossref_year({"created": {"date-parts": [[2019]]}}), 2019)
        self.assertIsNone(crossref.crossref_year({}))

    def test_fetch_encodes_doi_and_builds_meta(self):
        body = {"message": {
            "title": ["A title"],
            "author": [{"family": "Tang"}, {"given": "X"}, {"family": "Su"}],
            "created": {"date-parts": [[2020]]},
            "issued": {"date-parts": [[2016]]},
        }}
        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["url"] = req.full_url
            return _response(body)

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            meta = crossref.fetch_crossref_metadata("10.1002/(SICI)x;2-2")
        self.assertTrue(seen["url"].endswith("/works/10.1002/%28SICI%29x%3B2-2"))
        self.assertEqual(meta.authors, ["Tang", "Su"])
        self.assertEqual(meta.year, 2016)
        self.assertEqual(meta.title, "A title")

    def test_fetch_failure_returns_empty_meta(self):
        with patch("urllib.request.urlopen", side_effect=OSError("down")):
            meta = crossref.fetch_crossref_metadata("10.1/x")
        self.assertEqual(meta.authors, [])
        self.assertIsNone(meta.year)


if __name__ == "__main__":
    unittest.main()
