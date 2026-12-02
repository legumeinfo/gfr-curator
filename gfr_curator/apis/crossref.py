import urllib.parse
from rich.console import Console
from gfr_curator.apis.http_client import get_json
from gfr_curator.paper import PaperMeta

err_console = Console(stderr=True)

# Crossref date fields, best first. "created" is when the DOI was deposited, which can be
# years after publication for back-catalogue content, so it is only a last resort.
_YEAR_FIELDS = ("published-print", "published-online", "published", "issued", "created")


def crossref_year(message: dict):
    """Returns the publication year from a Crossref work record, or None."""
    for key in _YEAR_FIELDS:
        parts = (message.get(key) or {}).get("date-parts") or [[]]
        if parts and parts[0] and parts[0][0]:
            return parts[0][0]
    return None


def fetch_crossref_metadata(doi) -> PaperMeta:
    """
    Queries the Crossref API to retrieve publication metadata for a DOI.
    Returns a PaperMeta with title, authors and year (empty if the lookup fails).
    """
    try:
        crossref_url = f"https://api.crossref.org/works/{urllib.parse.quote(doi.strip(), safe='/')}"
        message = get_json(crossref_url).get("message", {})
    except Exception as e:
        err_console.print(f"[bold yellow][!] Warning: Failed to query Crossref for DOI {doi}: {e}[/bold yellow]")
        return PaperMeta(doi=doi)

    titles = message.get("title") or []
    authors = [a["family"].strip() for a in message.get("author", []) if a.get("family")]
    return PaperMeta(
        doi=doi,
        title=titles[0] if titles else None,
        journal=(message.get("container-title") or [None])[0],
        year=crossref_year(message),
        authors=authors,
    )
