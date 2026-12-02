import re
import yaml
from gfr_curator.paper import PaperMeta, PLACEHOLDER_AUTHOR, PLACEHOLDER_YEAR

_OBO_ID_RE = re.compile(r"^[A-Za-z]+_*\d*:[A-Z]*\d{5,}$")
_GENE_SYMBOL_RE = re.compile(r"^[A-Z][a-z]\S+$")
_DOI_RE = re.compile(r"10\.\d{4,9}.+")
_NONE_PREFIX_RE = re.compile(r"^none\b", re.IGNORECASE)


class _GFRYamlDumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow=flow, indentless=False)


class _DoubleQuotedStr(str):
    pass


def _represent_double_quoted(dumper, data):
    return dumper.represent_scalar("tag:yaml.org,2002:str", str(data), style='"')


_GFRYamlDumper.add_representer(_DoubleQuotedStr, _represent_double_quoted)


def strip_html_tags(text: str) -> str:
    """Strips HTML/XML formatting tags (<i>, <em>, <jats:italic>, <b>, <strong>, etc.) from text."""
    if not text or not isinstance(text, str):
        return ""
    return re.sub(
        r"</?(?:[a-zA-Z0-9_-]+:)?(?:i|em|italic|b|strong|bold|sub|sup|span|p|div)[^>]*>",
        "",
        str(text),
        flags=re.IGNORECASE,
    ).strip()


def normalize_scientific_name(name: str) -> str:
    """Normalizes a species name to 'Genus species' matching schema pattern ^[A-Z][a-z]+ [a-z]+$."""
    cleaned = " ".join(strip_html_tags(name).split())
    if not cleaned:
        return "Unknown species"
    parts = cleaned.split()
    if len(parts) >= 2:
        genus = re.sub(r"[^A-Za-z]", "", parts[0]).capitalize()
        species = re.sub(r"[^A-Za-z]", "", parts[1]).lower()
        if genus and species:
            return f"{genus} {species}"
    return cleaned


def species_symbol_prefix(scientific_name: str) -> str:
    """Derives the 2-letter GFR symbol prefix (e.g. 'Glycine max' -> 'Gm')."""
    parts = " ".join(strip_html_tags(scientific_name or "").split()).split()
    if len(parts) >= 2:
        g = re.sub(r"[^A-Za-z]", "", parts[0])
        s = re.sub(r"[^A-Za-z]", "", parts[1])
        if g and s:
            return f"{g[0].upper()}{s[0].lower()}"
    return ""


def normalize_gene_symbols(symbols, scientific_name: str = "") -> list:
    """
    Normalizes and deduplicates gene symbols to comply with GFR schema (^[A-Z][a-z]\\S+$):
    - Strips HTML tags and collapses internal whitespace to underscores.
    - Prepends the 2-letter species prefix (e.g. 'Gm') when missing.
    - Normalizes prefix casing when it matches the species prefix.
    """
    if not symbols:
        raw_list = []
    elif isinstance(symbols, str):
        raw_list = [symbols]
    else:
        raw_list = list(symbols)

    prefix = species_symbol_prefix(scientific_name)
    normalized = []
    seen = set()

    for item in raw_list:
        sym = " ".join(strip_html_tags(str(item)).split())
        if not sym or sym.lower() in ("none", "null", "~", "n/a", "unknown"):
            continue
        sym = re.sub(r"\s+", "_", sym)

        if prefix:
            if len(sym) >= 2 and sym[:2].lower() == prefix.lower():
                sym = prefix + sym[2:]
            elif not re.match(r"^[A-Z][a-z]", sym):
                sym = f"{prefix}{sym}"

        if not _GENE_SYMBOL_RE.match(sym):
            continue

        if sym not in seen:
            seen.add(sym)
            normalized.append(sym)

    if not normalized:
        return [f"{prefix}Unknown"] if prefix else ["Unknown"]
    return normalized


def truncate_phenotype_synopsis(text: str, max_len: int = 500) -> str:
    """Cleans and caps phenotype_synopsis at max_len characters on a sentence or word boundary."""
    cleaned = " ".join(strip_html_tags(text).split())
    if not cleaned or _NONE_PREFIX_RE.match(cleaned):
        return "Characterized in publication"
    if len(cleaned) <= max_len:
        return cleaned

    budget = max_len - 3
    snippet = cleaned[:budget]
    # Prefer breaking cleanly at a sentence boundary if it keeps at least half the budget
    sent_end = max(snippet.rfind(". "), snippet.rfind("; "))
    if sent_end >= max_len // 2:
        return snippet[: sent_end + 1].rstrip()

    word_end = snippet.rfind(" ")
    if word_end >= max_len // 2:
        snippet = snippet[:word_end]
    return snippet.rstrip(" ,;:") + "..."


def _non_none_text(text: str, fallback: str) -> str:
    cleaned = " ".join(strip_html_tags(text).split())
    if not cleaned or _NONE_PREFIX_RE.match(cleaned):
        return fallback
    return cleaned


def build_yaml_document(extracted, paper_meta: PaperMeta, resolved_traits, gensp, lis_gene_id="TODO_RESOLVE_LIS_ID"):
    """
    Serializes extracted metadata into an official GFR-compliant YAML structure.
    """
    raw_sci_name = extracted.get("scientific_name") or "Unknown species"
    sci_name = normalize_scientific_name(raw_sci_name)

    symbols = normalize_gene_symbols(extracted.get("gene_symbols"), sci_name)

    doc = {"scientific_name": sci_name}

    raw_locus = extracted.get("classical_locus")
    if raw_locus:
        clean_locus = " ".join(strip_html_tags(str(raw_locus)).split())
        if clean_locus and clean_locus.lower() not in ("null", "~") and not _NONE_PREFIX_RE.match(clean_locus):
            doc["classical_locus"] = clean_locus

    doc["gene_symbols"] = symbols

    raw_long_sym = extracted.get("gene_symbol_long")
    doc["gene_symbol_long"] = _non_none_text(raw_long_sym, symbols[0])

    pub_name = extracted.get("gene_model_pub_name")
    clean_pub_name = strip_html_tags(pub_name) if pub_name else ""
    if not clean_pub_name or clean_pub_name in ("~", "null", "None"):
        doc["gene_model_pub_name"] = _DoubleQuotedStr("~")
        effective_pub_name = None
    else:
        doc["gene_model_pub_name"] = clean_pub_name
        effective_pub_name = clean_pub_name

    if not lis_gene_id or "TODO" in str(lis_gene_id):
        clean_sym = re.sub(r"[^\w-]", "", symbols[0])
        target_name = effective_pub_name or clean_sym or "RESOLVE_LIS_ID"
        target_name = re.sub(r"[^\w.-]", "", str(target_name)).strip(".") or "RESOLVE_LIS_ID"
        lis_gene_id = f"{gensp}.TODO.TODO.{target_name}"
    else:
        lis_gene_id = str(lis_gene_id).strip()
    doc["gene_model_full_id"] = lis_gene_id

    conf = extracted.get("confidence", 3)
    try:
        conf = max(2, min(5, int(conf)))
    except (ValueError, TypeError):
        conf = 3
    doc["confidence"] = conf

    doc["curators"] = ["AI Curation Assistant"]

    raw_comments = extracted.get("comments") or ["Characterized in publication"]
    if isinstance(raw_comments, str):
        raw_comments = [raw_comments]
    comments = [c for c in (" ".join(strip_html_tags(str(item)).split()) for item in raw_comments) if c]
    doc["comments"] = comments or ["Characterized in publication"]

    doc["phenotype_synopsis"] = truncate_phenotype_synopsis(extracted.get("phenotype_synopsis") or "")

    traits = []
    for trait in (resolved_traits or []):
        if not isinstance(trait, dict):
            continue
        entity_name = _non_none_text(trait.get("entity_name") or "", "")
        entity = str(trait.get("entity") or "").strip()
        if not entity_name:
            continue
        if not _OBO_ID_RE.match(entity):
            entity = "TODO:0000000"
        traits.append({"entity_name": entity_name, "entity": entity})
    doc["traits"] = traits

    ref = {"citation": paper_meta.citation}
    doi = (paper_meta.doi or "").strip()
    if doi and _DOI_RE.search(doi):
        ref["doi"] = doi
    pmid = paper_meta.pmid
    if pmid and 1 <= int(pmid) <= 99999999:
        ref["pmid"] = int(pmid)
    doc["references"] = [ref]

    dumped = yaml.dump(
        doc,
        Dumper=_GFRYamlDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=4096,
    )
    return "---\n" + dumped


def resolve_filename(extracted, paper_meta: PaperMeta, gensp):
    """
    Returns a filename following the pattern:
    gensp.<FirstAuthor_LastName>_<SecondAuthor_LastName>_<Publication_Year>.yml
    If only one author is present:
    gensp.<FirstAuthor_LastName>_<Publication_Year>.yml
    """
    year = paper_meta.year or PLACEHOLDER_YEAR
    cleaned_authors = [c for c in (re.sub(r"[^\w-]", "", a) for a in paper_meta.authors) if c]
    author_prefix = "_".join(cleaned_authors[:2]) or PLACEHOLDER_AUTHOR
    return f"{gensp}.{author_prefix}_{year}.yml"
