import re
from typing import Dict, Optional, Tuple
from rich.console import Console
from gfr_curator.apis.http_client import get_json

err_console = Console(stderr=True)

OLS_SELECT_URL = "https://www.ebi.ac.uk/ols4/api/select"
_OBO_ID_RE = re.compile(r"^[A-Za-z]+_*\d*:[A-Z]*\d{5,}$")

# Answers from OLS for this process, keyed by (normalized keyword, ontologies). Trait keywords
# repeat across the genes of a paper, so each distinct keyword is looked up once. Failed
# lookups are not cached, so a transient error does not stick for the rest of the run.
_term_cache: Dict[Tuple[str, str], Optional[Dict[str, str]]] = {}


def clear_ontology_cache():
    _term_cache.clear()


def _best_match(docs) -> Optional[Dict[str, str]]:
    for match in docs:
        if match.get("is_obsolete"):
            continue
        label = match.get("label")
        obo_id = match.get("obo_id")
        if label and obo_id and _OBO_ID_RE.match(str(obo_id)) and not str(label).lower().startswith("none"):
            return {"entity_name": str(label), "entity": str(obo_id)}
    return None


def lookup_ontology_term(query, ontology="to,go,po,pato"):
    """
    Queries EMBL-EBI OLS4 API to find matching TO, GO, PO, or PATO terms.
    Returns {"entity_name", "entity"}; unmapped terms get the placeholder entity TODO:0000000.
    """
    key = (" ".join(str(query).split()).lower(), ontology)
    if key not in _term_cache:
        try:
            res_data = get_json(OLS_SELECT_URL, params={"q": query, "ontology": ontology})
            _term_cache[key] = _best_match(res_data.get("response", {}).get("docs", []))
        except Exception as e:
            err_console.print(f"[bold yellow][!] Warning: Failed to lookup ontology term '{query}': {e}[/bold yellow]")
            return {"entity_name": query, "entity": "TODO:0000000"}

    term = _term_cache[key]
    if term:
        return dict(term)
    return {
        "entity_name": query,
        "entity": "TODO:0000000"  # Schema-compliant fallback code for unmapped terms
    }
