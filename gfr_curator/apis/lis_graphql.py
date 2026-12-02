from rich.console import Console
from gfr_curator.apis.http_client import post_json
from gfr_curator.apis.lis_ids import choose_gene_identifier

err_console = Console(stderr=True)

LIS_GRAPHQL_URL = "https://graphql.lis.ncgr.org/"

_GENE_IDENTIFIER_QUERY = """
query GetGeneIdentifier($name: String!) {
  genes(name: $name) {
    results {
      identifier
    }
  }
}
"""


def resolve_lis_identifier(gene_model_pub_name):
    """
    Queries the LIS GraphQL endpoint for the LIS identifier
    given a published gene model name (e.g., 'Glyma.12G078000'). When the name exists in
    several assemblies, the preferred one is chosen (see choose_gene_identifier).
    Returns the identifier string or None if not found.
    """
    if not gene_model_pub_name:
        return None
    try:
        data = post_json(LIS_GRAPHQL_URL, {"query": _GENE_IDENTIFIER_QUERY, "variables": {"name": gene_model_pub_name}})
    except Exception as e:
        err_console.print(f"[bold red][!] Error querying LIS GraphQL API: {e}[/bold red]")
        return None
    results = ((data.get("data") or {}).get("genes") or {}).get("results") or []
    return choose_gene_identifier((r.get("identifier") for r in results), gene_model_pub_name)
