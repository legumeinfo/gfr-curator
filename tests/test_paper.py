import unittest
from gfr_curator.paper import PaperMeta, surname_from_name


class TestSurnameFromName(unittest.TestCase):
    def test_surname_initials_format(self):
        self.assertEqual(surname_from_name("Tang J"), "Tang")
        self.assertEqual(surname_from_name("van der Berg A"), "van der Berg")
        self.assertEqual(surname_from_name("Montes-Luz B"), "Montes-Luz")
        self.assertEqual(surname_from_name("Smith J.-P."), "Smith")

    def test_given_name_first_format(self):
        self.assertEqual(surname_from_name("Xiaofei Tang"), "Tang")
        self.assertEqual(surname_from_name("Jan van der Berg"), "van der Berg")
        self.assertEqual(surname_from_name("Maria da Silva"), "da Silva")
        self.assertEqual(surname_from_name("J. Smith"), "Smith")

    def test_single_token_and_empty(self):
        self.assertEqual(surname_from_name("Consortium"), "Consortium")
        self.assertIsNone(surname_from_name("  "))


class TestPaperMeta(unittest.TestCase):
    def test_citation_formats(self):
        self.assertEqual(PaperMeta(authors=["Tang", "Su", "Han"], year=2017).citation, "Tang, Su et al., 2017")
        self.assertEqual(PaperMeta(authors=["Tang", "Su"], year=2017).citation, "Tang, Su, 2017")
        self.assertEqual(PaperMeta(authors=["Tang"], year=2017).citation, "Tang, 2017")
        self.assertEqual(PaperMeta().citation, "Author, YEAR")

    def test_normalizes_year_and_pmid(self):
        meta = PaperMeta(year="2017-03-01", pmid="null")
        self.assertEqual(meta.year, 2017)
        self.assertIsNone(meta.pmid)
        self.assertEqual(PaperMeta(pmid=28204559).pmid, "28204559")

    def test_fill_missing_from_keeps_existing_values(self):
        meta = PaperMeta(doi="10.1/a", title="Kept", authors=[])
        filled = meta.fill_missing_from(PaperMeta(doi="10.1/other", title="Other", authors=["Li"], year=2020))
        self.assertEqual(meta.title, "Kept")
        self.assertEqual(meta.doi, "10.1/a")
        self.assertEqual(meta.authors, ["Li"])
        self.assertEqual(meta.year, 2020)
        self.assertEqual(sorted(filled), ["authors", "year"])

    def test_from_dict_ignores_unknown_keys(self):
        meta = PaperMeta.from_dict({"title": "T", "raw": "x", "first_author": "Li", "authors": ["Li"]})
        self.assertEqual(meta.title, "T")
        self.assertEqual(meta.first_author, "Li")


if __name__ == "__main__":
    unittest.main()
