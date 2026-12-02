import re
import xml.etree.ElementTree as ET
from rich.console import Console
from gfr_curator.apis.http_client import get_json, ncbi_params, request
from gfr_curator.paper import PaperMeta, surname_from_name

err_console = Console(stderr=True)

EUROPEPMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EUROPEPMC_TIMEOUT = 30  # seconds; Europe PMC searches can take 15-30 s at busy times
EUTILS_BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

def _europepmc_authors(paper: dict) -> list:
    """Author surnames from a Europe PMC result, preferring the structured authorList."""
    surnames = []
    for author in (paper.get("authorList") or {}).get("author", []) or []:
        name = author.get("lastName") or author.get("collectiveName") or surname_from_name(author.get("fullName", ""))
        if name:
            surnames.append(name.strip())
    if surnames:
        return surnames
    author_string = paper.get("authorString", "")
    for raw in author_string.rstrip(".").split(","):
        surname = surname_from_name(raw)
        if surname:
            surnames.append(surname)
    return surnames


def parse_pubmed_abstract(xml_data) -> str:
    """
    Extracts the abstract from PubMed EFetch XML. Structured abstracts have several
    AbstractText sections (BACKGROUND, RESULTS, ...): all of them are kept, with their labels.
    """
    root = ET.fromstring(xml_data)
    sections = []
    for el in root.findall(".//Abstract/AbstractText"):
        text = " ".join("".join(el.itertext()).split())
        if not text:
            continue
        label = el.get("Label")
        sections.append(f"{label}: {text}" if label else text)
    return "\n\n".join(sections)


def fetch_ncbi_metadata(doi) -> PaperMeta:
    """
    Queries Europe PMC and PubMed EFetch to resolve PMIDs and get abstracts.
    """
    meta = PaperMeta(doi=doi)

    # 1. Query Europe PMC to resolve DOI metadata
    try:
        res_data = get_json(EUROPEPMC_SEARCH_URL, params={
            "query": f'DOI:"{doi}"',
            "format": "json",
            "resultType": "core",
        }, timeout=EUROPEPMC_TIMEOUT)
        results = res_data.get("resultList", {}).get("result", [])
        if results:
            paper = results[0]
            meta = PaperMeta(
                doi=doi,
                pmid=paper.get("pmid"),
                title=paper.get("title"),
                journal=paper.get("journalTitle") or (paper.get("journalInfo") or {}).get("journal", {}).get("title"),
                year=paper.get("pubYear"),
                authors=_europepmc_authors(paper),
            )
    except Exception as e:
        err_console.print(f"[bold yellow][!] Warning: Failed to query Europe PMC: {e}[/bold yellow]")

    # 2. Get abstract from NCBI E-utilities if PMID resolved
    if meta.pmid:
        try:
            xml_data = request(f"{EUTILS_BASE_URL}/efetch.fcgi", params=ncbi_params(db="pubmed", id=meta.pmid, retmode="xml"))
            meta.abstract = parse_pubmed_abstract(xml_data)
        except Exception as e:
            err_console.print(f"[bold red][!] Warning: Failed to fetch abstract from NCBI: {e}[/bold red]")

    return meta

def search_gene_model_by_symbol(symbol, organism):
    """
    Searches the NCBI Gene database using a gene symbol and organism to find
    its gene model identifier (e.g. searching GmCIF1 returns Glyma.17G036300).
    """
    try:
        # 1. Search for Gene ID
        query = f"{symbol}[Gene Name] AND {organism}[Organism]"
        data = get_json(f"{EUTILS_BASE_URL}/esearch.fcgi", params=ncbi_params(db="gene", term=query, retmode="json"))
        idlist = data.get("esearchresult", {}).get("idlist", [])

        if not idlist:
            return None
            
        # 2. Fetch Gene Summary for Aliases
        gene_id = idlist[0]
        sum_data = get_json(f"{EUTILS_BASE_URL}/esummary.fcgi", params=ncbi_params(db="gene", id=gene_id, retmode="json"))
        aliases = sum_data.get("result", {}).get(gene_id, {}).get("otheraliases", "")

        # Try to find a standard plant model format (e.g., GLYMA_17G036300v4 -> Glyma.17G036300)
        match = re.search(r'(?i)(glyma|aradu|medtr)[_\.]?(\d+[a-z]\d+)(?:v\d+)?', aliases)
        if match:
            prefix = match.group(1).capitalize()
            body = match.group(2)
            return f"{prefix}.{body}"
            
        return None
    except Exception as e:
        err_console.print(f"[bold yellow][!] Warning: Failed to query NCBI Gene for symbol: {e}[/bold yellow]")
        return None
