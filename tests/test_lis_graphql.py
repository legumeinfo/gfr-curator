import unittest
from unittest.mock import patch
from gfr_curator.apis.lis_graphql import resolve_lis_identifier

class TestLISGraphQL(unittest.TestCase):
    
    @patch('gfr_curator.apis.lis_graphql.post_json')
    def test_resolve_lis_identifier_found(self, mock_post):
        # Setup mock response
        mock_post.return_value = {
            "data": {
                "genes": {
                    "results": [
                        {"identifier": "glyma.Wm82.gnm2.ann1.Glyma.12G078000"}
                    ]
                }
            }
        }
        
        identifier = resolve_lis_identifier("Glyma.12G078000")
        self.assertEqual(identifier, "glyma.Wm82.gnm2.ann1.Glyma.12G078000")
        
        # Verify call
        mock_post.assert_called_once()
        args, kwargs = mock_post.call_args
        self.assertEqual(args[1]['variables']['name'], "Glyma.12G078000")

    @patch('gfr_curator.apis.lis_graphql.post_json')
    def test_resolve_lis_identifier_not_found(self, mock_post):
        mock_post.return_value = {
            "data": {
                "genes": {
                    "results": []
                }
            }
        }
        
        identifier = resolve_lis_identifier("UnknownGene")
        self.assertIsNone(identifier)

    def test_resolve_lis_identifier_none_input(self):
        identifier = resolve_lis_identifier(None)
        self.assertIsNone(identifier)

    @patch('gfr_curator.apis.lis_graphql.post_json')
    def test_prefers_wm82_gnm4_over_enrei(self, mock_post):
        # Order as returned by graphql.lis.ncgr.org for Glyma.17G036300
        mock_post.return_value = {"data": {"genes": {"results": [
            {"identifier": "glyma.Enrei.gnm3.ann1.Glyma.17G036300.v4.JE1"},
            {"identifier": "glyma.Wm82.gnm6.ann1.Glyma.17G036300"},
            {"identifier": "glyma.Wm82.gnm4.ann1.Glyma.17G036300"},
            {"identifier": "glyma.Wm82.gnm2.ann1.Glyma.17G036300"},
        ]}}}
        self.assertEqual(resolve_lis_identifier("Glyma.17G036300"), "glyma.Wm82.gnm4.ann1.Glyma.17G036300")


class TestChooseGeneIdentifier(unittest.TestCase):
    def test_rules(self):
        from gfr_curator.apis.lis_ids import choose_gene_identifier as choose
        name = "Glyma.17G036300"
        enrei = "glyma.Enrei.gnm3.ann1.Glyma.17G036300.v4.JE1"
        # Exact-name match beats a suffixed variant, Wm82 beats other cultivars
        self.assertEqual(choose([enrei, "glyma.Wm82.gnm6.ann1.Glyma.17G036300"], name), "glyma.Wm82.gnm6.ann1.Glyma.17G036300")
        self.assertEqual(choose(["glyma.Lee.gnm2.ann1.Glyma.17G036300", "glyma.Wm82.gnm6.ann1.Glyma.17G036300"], name),
                         "glyma.Wm82.gnm6.ann1.Glyma.17G036300")
        # gnm4 beats gnm6, gnm6 beats gnm2; a lone non-exact match is still returned
        self.assertEqual(choose(["glyma.Wm82.gnm6.ann1.Glyma.17G036300", "glyma.Wm82.gnm4.ann1.Glyma.17G036300"], name),
                         "glyma.Wm82.gnm4.ann1.Glyma.17G036300")
        self.assertEqual(choose(["glyma.Wm82.gnm2.ann1.Glyma.17G036300", "glyma.Wm82.gnm6.ann1.Glyma.17G036300"], name),
                         "glyma.Wm82.gnm6.ann1.Glyma.17G036300")
        self.assertEqual(choose([enrei], name), enrei)
        # Other species: single result unchanged, and empty input gives None
        self.assertEqual(choose(["medtr.A17_HM341.gnm4.ann2.Medtr1g010270"], "Medtr1g010270"), "medtr.A17_HM341.gnm4.ann2.Medtr1g010270")
        self.assertIsNone(choose([], name))

if __name__ == '__main__':
    unittest.main()
