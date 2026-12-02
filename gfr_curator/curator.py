import os
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple
from gfr_curator.apis.ncbi import fetch_ncbi_metadata, search_gene_model_by_symbol
from gfr_curator.apis.crossref import fetch_crossref_metadata
from gfr_curator.apis.ols import lookup_ontology_term
from gfr_curator.apis.lis_graphql import resolve_lis_identifier
from gfr_curator.apis.intermine import resolve_symbol_intermine, resolve_gene_name_intermine
from gfr_curator.apis.legumista_mcp import LegumistaMCPClient, DEFAULT_LEGUMISTA_URL
from gfr_curator.errors import CurationError
from gfr_curator.paper import PaperMeta
from gfr_curator.pdf_extractor import extract_text_from_pdf, extract_doi_from_pdf, title_appears_in_text
from gfr_curator.llm import query_llm
from gfr_curator.yaml_generator import build_yaml_document, resolve_filename
from gfr_curator.validator import validate_yaml_file
from rich.console import Console
from rich.syntax import Syntax
from rich.panel import Panel
from rich.markup import escape

console = Console()
err_console = Console(stderr=True)

# Soybean Wm82.a2/a4-style gene model names (e.g. Glyma.17G036300). Older Wm82.a1 names
# (e.g. Glyma02g17170) belong to a different assembly and must not get this prefix.
# The registry's soybean records use the gnm4 assembly.
_GLYMA_A2_NAME_RE = re.compile(r"^Glyma\.\d{2}G\d{6}$")
_SOYBEAN_DEFAULT_PREFIX = "glyma.Wm82.gnm4.ann1."


def unique_output_path(filename: str) -> str:
    """Returns filename, or filename with a -2, -3, ... suffix if a file by that name already exists."""
    if not os.path.exists(filename):
        return filename
    base, ext = os.path.splitext(filename)
    n = 2
    while os.path.exists(f"{base}-{n}{ext}"):
        n += 1
    return f"{base}-{n}{ext}"


def gensp_code(scientific_name: str) -> str:
    """Five-letter LIS genus/species code: 'Glycine max' -> 'glyma'."""
    parts = (scientific_name or "").strip().split()
    genus = parts[0].lower()[:3] if parts else "gen"
    species = parts[1].lower()[:2] if len(parts) >= 2 else "sp"
    return f"{genus}{species}"


@dataclass
class GeneIdResult:
    """Outcome of resolving one gene to an LIS identifier."""
    lis_gene_id: str
    source: Optional[str] = None  # where the ID came from; None for a placeholder
    guessed: bool = False          # True when the ID was inferred, not found in a database

    @property
    def resolved(self) -> bool:
        return self.source is not None and not self.guessed


def format_rich_text(text: str) -> str:
    """
    Formats text containing HTML/XML tags (<i>, <em>, <jats:italic>, <b>, <strong>) for display in Rich console.
    Escapes non-markup brackets to prevent markup errors, and converts HTML italics/bold to Rich tags.
    """
    if not text or not isinstance(text, str):
        return ""
    escaped = escape(str(text))
    # Convert HTML/XML italics tags (<i>, <em>, <jats:italic>, &lt;i&gt;, etc.) to Rich [italic]
    escaped = re.sub(
        r'(?:<(?:\w+:)?(?:i|em|italic)>|&lt;(?:\w+:)?(?:i|em|italic)&gt;)(.*?)(?:</(?:\w+:)?(?:i|em|italic)>|&lt;/(?:\w+:)?(?:i|em|italic)&gt;)',
        r'[italic]\1[/italic]',
        escaped,
        flags=re.IGNORECASE
    )
    # Convert HTML/XML bold tags (<b>, <strong>, <jats:bold>, etc.) to Rich [bold]
    escaped = re.sub(
        r'(?:<(?:\w+:)?(?:b|strong|bold)>|&lt;(?:\w+:)?(?:b|strong|bold)&gt;)(.*?)(?:</(?:\w+:)?(?:b|strong|bold)>|&lt;/(?:\w+:)?(?:b|strong|bold)&gt;)',
        r'[bold]\1[/bold]',
        escaped,
        flags=re.IGNORECASE
    )
    # Strip any dangling or orphan unclosed tags
    escaped = re.sub(
        r'(?:</?(?:\w+:)?(?:i|em|italic|b|strong|bold)>|&lt;/?(?:\w+:)?(?:i|em|italic|b|strong|bold)&gt;)',
        '',
        escaped,
        flags=re.IGNORECASE
    )
    return escaped

class GFRCurator:
    def __init__(self, doi=None, api_key=None, model=None, use_mcp=True, mcp_url=None, debug=False, pdf_path=None, llm_timeout=None):
        self.doi = doi
        self.api_key = api_key
        self.model = model
        self.use_mcp = use_mcp
        self.mcp_url = mcp_url
        self.debug = debug
        self.pdf_path = os.path.abspath(pdf_path) if pdf_path else None
        self.llm_timeout = llm_timeout
        self.mcp_client = None
        self.doi_from_pdf = False  # True when the DOI was detected in the PDF, not given by the user

    def _debug_msg(self, message: str):
        if self.debug:
            console.print(f"[dim yellow][DEBUG] {message}[/dim yellow]")

    def _debug_panel(self, content: str, title: str):
        if self.debug:
            console.print(Panel(
                content,
                title=f"[bold yellow]{title}[/bold yellow]",
                border_style="yellow",
                expand=False
            ))

    @property
    def _model_display(self) -> str:
        return (self.model or os.environ.get("LLM_MODEL") or os.environ.get("GFR_MODEL")
                or os.environ.get("GEMINI_MODEL") or "Gemini (LiteLLM)")

    # ------------------------------------------------------------------
    # Pipeline
    # ------------------------------------------------------------------

    def execute(self):
        if self.pdf_path:
            self._resolve_pdf_doi()

        self._debug_panel(
            f"[bold]Target DOI:[/bold] {self.doi}\n"
            f"[bold]Local PDF:[/bold] {self.pdf_path or 'None (using web retrieval)'}\n"
            f"[bold]Model:[/bold] {self._model_display}\n"
            f"[bold]MCP Enabled:[/bold] {self.use_mcp} (URL: {self.mcp_url or DEFAULT_LEGUMISTA_URL})\n"
            f"[bold]Debug Mode:[/bold] Enabled (displaying diagnostic details)",
            "Debug: Configuration"
        )

        self._connect_mcp()
        full_text = self._load_pdf_text() if self.pdf_path else None
        paper_meta, web_text = self._resolve_metadata()
        if full_text and self.doi_from_pdf:
            self._check_detected_doi(paper_meta, full_text)
        full_text = full_text or web_text
        self._print_paper_summary(paper_meta, full_text)

        if not paper_meta.abstract and not full_text:
            raise CurationError("No abstract or text could be fetched for this paper, cannot perform LLM extraction.")

        extracted_list = self._extract_genes(paper_meta, full_text)
        if not extracted_list:
            console.print("\n[bold yellow][!] No curatable gene function records were identified for this paper.[/bold yellow]")
            console.print("[dim]The publication may be a genome assembly, review, methodology, or does not characterize specific gene models or functional phenotypes.[/dim]\n")
            return None
        self._debug_msg(f"Extracted {len(extracted_list)} gene entity candidate(s) from LLM output.")

        yaml_docs = []
        ids_to_check = []
        output_filename = None
        for idx, extracted in enumerate(extracted_list, start=1):
            yaml_content, gensp, id_result = self._process_gene(idx, extracted, paper_meta)
            yaml_docs.append(yaml_content)
            if id_result.source:
                ids_to_check.append(id_result.lis_gene_id)
            if not output_filename:
                output_filename = resolve_filename(extracted, paper_meta, gensp)
                self._debug_msg(f"Resolved draft output filename: '{output_filename}'")

        if self.mcp_client and self.doi:
            self._verify_ids(ids_to_check)

        return self._write_output(output_filename, "".join(yaml_docs))

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------

    def _resolve_pdf_doi(self):
        """Validates the local PDF and detects its DOI; fills self.doi if none was given."""
        if not os.path.isfile(self.pdf_path):
            raise CurationError(f"PDF file not found: {self.pdf_path}")
        self._debug_msg(f"Scanning '{self.pdf_path}' for publication DOI...")
        detected_doi = extract_doi_from_pdf(self.pdf_path)
        if detected_doi:
            console.print(f"[bold green][+] Detected DOI from PDF:[/bold green] [cyan]{detected_doi}[/cyan]")
        else:
            console.print("[yellow][!] No DOI detected in the PDF.[/yellow]")

        if not self.doi:
            if not detected_doi:
                raise CurationError(
                    "Could not detect a DOI from the PDF file.",
                    hint="Please provide one: gfr-curate DOI --pdf PATH",
                )
            self.doi = detected_doi
            self.doi_from_pdf = True
        elif detected_doi and detected_doi.lower() != self.doi.strip().lower():
            console.print(
                f"[bold yellow][!] Warning: Provided DOI ({self.doi}) differs from the DOI detected in the PDF "
                f"({detected_doi}). Using the provided DOI.[/bold yellow]"
            )

    def _check_detected_doi(self, meta: PaperMeta, pdf_text: str):
        """Warns when the paper found for a PDF-detected DOI does not look like the PDF."""
        if not meta.title:
            return
        if title_appears_in_text(meta.title, pdf_text) is False:
            console.print(
                f"[bold yellow][!] Warning: the title of {self.doi} (\"{format_rich_text(meta.title)}\") "
                f"was not found in the PDF. The detected DOI may belong to a cited paper; if so, pass "
                f"the right one with: gfr-curate DOI --pdf PATH[/bold yellow]"
            )
        else:
            self._debug_msg("Detected DOI's title matches the PDF text.")

    def _connect_mcp(self):
        if not self.use_mcp:
            self._debug_msg("Legumista MCP is disabled via flag. Direct API lookups will be used.")
            return
        self._debug_msg(f"Initializing connection to Legumista MCP server: {self.mcp_url or DEFAULT_LEGUMISTA_URL}")
        with console.status("[bold cyan]Connecting to Legumista MCP server...[/bold cyan]", spinner="dots"):
            self.mcp_client = LegumistaMCPClient(self.mcp_url)
            if self.mcp_client.is_healthy():
                console.print(f"[bold green][+] Legumista MCP connected:[/bold green] [cyan]{self.mcp_client.base_url}[/cyan]")
                self._debug_msg(f"MCP handshake successful (session_id: {self.mcp_client.session_id or 'none'})")
            else:
                console.print(f"[bold yellow][!] Legumista MCP unavailable at {self.mcp_client.base_url}. Falling back to direct API mode.[/bold yellow]")
                self._debug_msg("MCP endpoint unreachable or failed handshake. Falling back to direct REST & InterMine queries.")
                self.mcp_client = None

    def _load_pdf_text(self) -> str:
        self._debug_msg(f"Loading full text from local PDF: '{self.pdf_path}'...")
        try:
            full_text = extract_text_from_pdf(self.pdf_path)
        except Exception as e:
            raise CurationError(f"Could not extract text from local PDF: {e}") from e
        self._debug_msg(f"Extracted {len(full_text):,} characters from local PDF.")
        return full_text

    def _resolve_metadata(self) -> Tuple[PaperMeta, Optional[str]]:
        """
        Resolves publication metadata (Europe PMC/PubMed, then OpenAlex, then Crossref) and,
        when no local PDF was given, open-access full text via Legumista.
        Returns (paper_meta, web_full_text).
        """
        step5_desc = "5. [Local PDF provided: skipping web full-text retrieval]" if self.pdf_path else "5. Check Legumista MCP 'read_paper' for open-access full-text retrieval."
        self._debug_panel(
            f"Resolving metadata for DOI '{self.doi}':\n"
            f"1. Query Europe PMC REST API for PMID, title, authors, and publication year.\n"
            f"2. Query NCBI E-utilities (efetch) for abstract XML if PMID was resolved.\n"
            f"3. Query Legumista MCP 'openalex_by_doi' to enrich missing fields.\n"
            f"4. Fallback to Crossref API if abstract is still not found.\n"
            f"{step5_desc}",
            "Debug: Metadata Retrieval"
        )

        web_text = None
        with console.status("[bold cyan]Fetching metadata and publication...[/bold cyan]", spinner="dots"):
            self._debug_msg(f"Querying Europe PMC / NCBI EFetch for DOI '{self.doi}'...")
            meta = fetch_ncbi_metadata(self.doi)
            meta.doi = self.doi
            self._debug_msg(
                f"NCBI / Europe PMC result: PMID={meta.pmid}, "
                f"Title={'resolved' if meta.title else 'missing'}, Year={meta.year}, "
                f"Authors={len(meta.authors)}, Abstract={len(meta.abstract)} chars"
            )

            if self.mcp_client:
                self._debug_msg(f"Querying OpenAlex via Legumista MCP 'openalex_by_doi' for '{self.doi}'...")
                oa_data = self.mcp_client.openalex_by_doi(self.doi)
                if oa_data:
                    filled = meta.fill_missing_from(PaperMeta.from_dict(oa_data))
                    self._debug_msg(f"Filled from OpenAlex: {', '.join(filled) or 'nothing missing'}")

            if not meta.abstract:
                self._debug_msg("Abstract missing after Europe PMC and OpenAlex. Initiating Crossref API fallback...")
                console.print("[bold yellow][!] No abstract retrieved from PubMed/OpenAlex. Checking Crossref for metadata...[/bold yellow]")
                filled = meta.fill_missing_from(fetch_crossref_metadata(self.doi))
                self._debug_msg(f"Filled from Crossref: {', '.join(filled) or 'nothing'}")

            self._debug_msg(f"Derived GFR citation: '{meta.citation}'")

            if not self.pdf_path and self.mcp_client:
                self._debug_msg("Attempting open-access full text retrieval via Legumista 'read_paper'...")
                web_text = self.mcp_client.read_paper(self.doi)
                if web_text:
                    self._debug_msg(f"Open-access full text retrieved ({len(web_text):,} chars). Will provide body excerpt to LLM.")
                else:
                    self._debug_msg("Full text not available open-access. Falling back to abstract only.")

        return meta, web_text

    def _print_paper_summary(self, meta: PaperMeta, full_text: Optional[str]):
        console.print("\n[bold green][+] Paper Resolved:[/bold green]")
        console.print(f"    [bold]Title:[/bold]    {format_rich_text(meta.title) or '[dim]unknown[/dim]'}")
        console.print(f"    [bold]Citation:[/bold] {meta.citation}")
        console.print(f"    [bold]PMID:[/bold]     {meta.pmid or '[dim]none[/dim]'}")
        console.print(f"    [bold]DOI:[/bold]      {meta.doi}")
        if full_text and self.pdf_path:
            console.print(f"    [bold]Full Text:[/bold] [green]Loaded from local PDF ({len(full_text):,} chars: {os.path.basename(self.pdf_path)})[/green]\n")
        elif full_text:
            console.print(f"    [bold]Full Text:[/bold] [green]Retrieved ({len(full_text):,} chars via Legumista OA)[/green]\n")
        else:
            console.print("    [bold]Full Text:[/bold] [dim]Not available open-access (using abstract)[/dim]\n")

    def _extract_genes(self, meta: PaperMeta, full_text: Optional[str]) -> list:
        self._debug_panel(
            f"Prompting LLM to extract structured biocuration records from publication:\n"
            f"- Model: {self._model_display}\n"
            f"- Abstract: {len(meta.abstract):,} chars\n"
            f"- Full Text Available: {'Yes (' + str(len(full_text)) + ' chars)' if full_text else 'No'}\n"
            f"- Expected Output: JSON containing species, gene symbols, published gene model, confidence score (2-5), functional comments, phenotype synopsis, traits, and curation notes.",
            "Debug: LLM Extraction"
        )
        llm_kwargs = dict(api_key=self.api_key, model=self.model, full_text=full_text, debug=self.debug)
        if self.llm_timeout is not None:
            llm_kwargs["timeout"] = self.llm_timeout
        with console.status(f"[bold cyan]Contacting LLM ({self._model_display})...[/bold cyan]", spinner="dots"):
            extracted = query_llm(meta.abstract, **llm_kwargs)
        if isinstance(extracted, dict):
            extracted = [extracted]
        return extracted or []

    def _process_gene(self, idx: int, extracted: dict, meta: PaperMeta) -> Tuple[str, str, GeneIdResult]:
        """Resolves IDs and ontology terms for one extracted gene and renders its YAML document."""
        gene_symbols = extracted.get("gene_symbols") or ["Unknown"]
        if isinstance(gene_symbols, str):
            gene_symbols = [gene_symbols]
        symbol_label = gene_symbols[0]
        console.print(f"[*] Processing extracted gene: [bold magenta]{symbol_label}[/bold magenta]...")

        if self.debug:
            summary_lines = [
                f"[bold]Candidate #{idx}:[/bold] {symbol_label}",
                f"[bold]Scientific Name:[/bold] {extracted.get('scientific_name') or 'Unknown'}",
                f"[bold]Symbols:[/bold] {', '.join(gene_symbols)}",
                f"[bold]Long Name:[/bold] {extracted.get('gene_symbol_long') or '~'}",
                f"[bold]Published Model:[/bold] {extracted.get('gene_model_pub_name') or '~'}",
                f"[bold]Assigned Confidence:[/bold] {extracted.get('confidence', 3)}/5",
                f"[bold]Identified Traits:[/bold] {', '.join(extracted.get('traits', [])) or 'None'}"
            ]
            notes = extracted.get("curation_notes") or extracted.get("reasoning")
            if notes:
                summary_lines.append(f"\n[italic bold]Extraction Notes:[/italic bold]\n{notes}")
            self._debug_panel("\n".join(summary_lines), f"Debug: Gene Candidate '{symbol_label}'")

        sci_name = (extracted.get("scientific_name") or "").strip()
        gensp = gensp_code(sci_name)
        self._debug_msg(f"Species '{sci_name}' parsed -> gensp code '{gensp}'")

        primary_symbol = symbol_label if symbol_label != "Unknown" else None
        id_result = self._resolve_gene_id(extracted, primary_symbol, sci_name, gensp)

        pub_name = _clean_pub_name(extracted.get("gene_model_pub_name"))
        resolved_traits = self._map_traits(extracted.get("traits", []), pub_name, symbol_label)

        self._debug_msg(f"Building YAML document structure for gene '{symbol_label}'...")
        yaml_content = build_yaml_document(extracted, meta, resolved_traits, gensp, id_result.lis_gene_id)
        return yaml_content, gensp, id_result

    def _resolve_gene_id(self, extracted: dict, primary_symbol: Optional[str], sci_name: str, gensp: str) -> GeneIdResult:
        """
        Resolves the canonical LIS gene ID, trying in order: Legumista mine_gene_symbol,
        direct InterMine symbol lookup, published model name lookup (InterMine/GraphQL), and
        NCBI Gene. Fills in extracted['gene_model_pub_name'] / ['gene_symbol_long'] when a
        database record provides them. Falls back to a '<gensp>.TODO.TODO.<name>' placeholder.
        """
        symbol_label = primary_symbol or "Unknown"
        pub_name = _clean_pub_name(extracted.get("gene_model_pub_name"))

        self._debug_panel(
            f"Resolving canonical LIS gene identifier for '{symbol_label}':\n"
            f"1. Query Legumista MCP 'mine_gene_symbol' using symbol='{primary_symbol}' and taxon='{sci_name}'.\n"
            f"2. If unresolved, run direct LegumeMine PathQuery for symbol='{primary_symbol}'.\n"
            f"3. If published model name ('{pub_name or '~'}') is present, resolve assembly identifier in InterMine/GraphQL.\n"
            f"4. If still unresolved and no model name is known, search NCBI Gene for symbol='{primary_symbol}' in organism '{sci_name}'.\n"
            f"5. Fall back to schema-compliant placeholder '{gensp}.TODO.TODO.<name>' if no database match found.",
            f"Debug: Identifier Resolution for '{symbol_label}'"
        )

        def adopt_record(rec: dict) -> Optional[str]:
            """Takes pub name / long symbol from a symbol-lookup record; returns its full ID."""
            nonlocal pub_name
            if not pub_name and rec.get("gene_model_pub_name"):
                pub_name = rec["gene_model_pub_name"]
                extracted["gene_model_pub_name"] = pub_name
                self._debug_msg(f"Updated published model name to: {pub_name}")
            if rec.get("symbol_long") and extracted.get("gene_symbol_long") in (None, "", primary_symbol):
                extracted["gene_symbol_long"] = rec["symbol_long"]
                self._debug_msg(f"Updated long symbol name to: {rec['symbol_long']}")
            return rec.get("gene_model_full_id")

        # 1. Legumista mine_gene_symbol
        if self.mcp_client and primary_symbol:
            self._debug_msg(f"Step 1: Querying Legumista MCP mine_gene_symbol(symbol='{primary_symbol}', taxon='{sci_name}')")
            with console.status(f"Resolving '{primary_symbol}' via Legumista mine_gene_symbol...", spinner="dots"):
                records = self.mcp_client.mine_gene_symbol(primary_symbol, taxon=sci_name)
            if records:
                clean_doi = (self.doi or "").strip().lower()
                rec = next((r for r in records if (r.get("doi") or "").strip().lower() == clean_doi), records[0])
                self._debug_msg(f"Legumista MCP returned {len(records)} record(s); using: {rec}")
                full_id = adopt_record(rec)
                if full_id:
                    console.print(f"    -> [green]Resolved via Legumista InterMine: {pub_name} ({full_id})[/green]")
                    return GeneIdResult(full_id, source="legumista")
            else:
                self._debug_msg("No matching records found in Legumista MCP for this symbol.")

        # 2. Direct InterMine symbol lookup
        if primary_symbol:
            self._debug_msg(f"Step 2: Querying direct InterMine PathQuery for symbol '{primary_symbol}' (target_doi='{self.doi}')")
            rec = resolve_symbol_intermine(primary_symbol, target_doi=self.doi)
            if rec:
                self._debug_msg(f"Direct InterMine returned match: {rec}")
                full_id = adopt_record(rec)
                if full_id:
                    console.print(f"    -> [green]Resolved via direct InterMine: {pub_name} ({full_id})[/green]")
                    return GeneIdResult(full_id, source="intermine")
            else:
                self._debug_msg("Direct InterMine PathQuery returned no results.")

        # 3. Published model name lookup
        if pub_name:
            self._debug_msg(f"Step 3: Resolving published model name '{pub_name}' in InterMine / GraphQL...")
            with console.status(f"Resolving model name '{pub_name}' in InterMine...", spinner="dots"):
                full_id = resolve_gene_name_intermine(pub_name) or resolve_lis_identifier(pub_name)
            if full_id:
                console.print(f"    -> [green]Found canonical identifier: {full_id}[/green]")
                return GeneIdResult(full_id, source="model-name")

            if gensp == "glyma" and _GLYMA_A2_NAME_RE.match(pub_name):
                guess = f"{_SOYBEAN_DEFAULT_PREFIX}{pub_name}"
                console.print(
                    f"    -> [yellow]'{pub_name}' not found in LIS; using unverified soybean default "
                    f"assembly ID {guess}. Please check it.[/yellow]"
                )
                return GeneIdResult(guess, source="soybean-default", guessed=True)
            self._debug_msg(f"Model name '{pub_name}' not resolved in InterMine/GraphQL.")

        # 4. NCBI Gene alias search, only when no model name is known
        elif primary_symbol and sci_name:
            self._debug_msg(f"Step 4: Searching NCBI Gene for symbol '{primary_symbol}' in organism '{sci_name}'...")
            with console.status(f"Searching NCBI Gene for symbol '{primary_symbol}'...", spinner="dots"):
                ncbi_name = search_gene_model_by_symbol(primary_symbol, sci_name)
            if ncbi_name:
                console.print(f"    -> Found gene model mapping via NCBI: [green]{ncbi_name}[/green]")
                pub_name = ncbi_name
                extracted["gene_model_pub_name"] = ncbi_name
                full_id = resolve_gene_name_intermine(ncbi_name) or resolve_lis_identifier(ncbi_name)
                if full_id:
                    self._debug_msg(f"Resolved NCBI model name in InterMine: {full_id}")
                    return GeneIdResult(full_id, source="ncbi")
            else:
                self._debug_msg("NCBI Gene search returned no matching gene model alias.")

        # 5. Placeholder
        target = pub_name or primary_symbol or "RESOLVE_LIS_ID"
        placeholder = f"{gensp}.TODO.TODO.{target}"
        self._debug_msg(f"LIS ID unresolved; assigned schema-compliant placeholder: {placeholder}")
        return GeneIdResult(placeholder)

    def _map_traits(self, trait_list: List[str], pub_name: Optional[str], symbol_label: str) -> List[dict]:
        """Maps trait keywords to ontology terms (OLS) and adds curated GO terms from Legumista."""
        self._debug_panel(
            f"Mapping trait keywords to standardized ontology terms:\n"
            f"- Trait keywords: {trait_list}\n"
            f"- Ontology sources: EMBL-EBI OLS4 (Trait Ontology TO, Gene Ontology GO, Plant Ontology PO, PATO)\n"
            f"- Curated annotations: Checking Legumista 'mine_gene_ontology' for '{pub_name or '~'}'",
            f"Debug: Ontology Mapping for '{symbol_label}'"
        )
        resolved, seen = [], set()

        def add(term):
            if term["entity"] not in seen:
                seen.add(term["entity"])
                resolved.append(term)

        for trait_kw in trait_list or []:
            self._debug_msg(f"Querying EBI OLS4 select API for trait keyword: '{trait_kw}'...")
            with console.status(f"Querying EBI OLS for ontology term: '{trait_kw}'...", spinner="dots"):
                term = lookup_ontology_term(trait_kw)
            self._debug_msg(f"OLS4 match for '{trait_kw}': {term.get('entity')} ({term.get('entity_name')})")
            add(term)

        if self.mcp_client and pub_name:
            self._debug_msg(f"Checking Legumista MCP mine_gene_ontology for curated annotations on '{pub_name}'...")
            with console.status(f"Checking Legumista for curated GO terms on '{pub_name}'...", spinner="dots"):
                go_terms = self.mcp_client.mine_gene_ontology(pub_name)
            self._debug_msg(f"Retrieved {len(go_terms)} curated GO term(s) from Legumista: {[gt['entity'] for gt in go_terms]}")
            for gt in go_terms:
                add(gt)
        return resolved

    def _verify_ids(self, gene_ids: List[str]):
        """Checks the DOI and resolved gene IDs against LIS with Legumista verify_ids."""
        verify_parts = [f"DOI: {self.doi}"]
        if gene_ids:
            verify_parts.append(f"genes: {', '.join(gene_ids)}")
        verify_query = ", ".join(verify_parts)
        self._debug_panel(
            f"Validating resolved identifiers against the live LIS database via Legumista MCP 'verify_ids':\n"
            f"Query: {verify_query}",
            "Debug: Identifier Verification"
        )
        with console.status("[bold cyan]Verifying identifiers with Legumista verify_ids...[/bold cyan]", spinner="dots"):
            report = self.mcp_client.verify_ids(verify_query)
        console.print("\n[bold cyan]=== Legumista Identifier Verification ===[/bold cyan]")
        for line in report.splitlines():
            formatted = format_rich_text(line)
            if "FOUND" in line and "NOT FOUND" not in line:
                console.print(f"[green]{formatted}[/green]")
            elif "NOT FOUND" in line or "MISMATCH" in line or "RETRACTED" in line:
                console.print(f"[yellow]{formatted}[/yellow]")
            else:
                console.print(f"[dim]{formatted}[/dim]")
        console.print("=========================================\n")

    def _write_output(self, filename: str, final_yaml: str) -> Optional[str]:
        """Writes the draft (never overwriting an existing file), shows it, and validates it."""
        target = unique_output_path(filename)
        if target != filename:
            console.print(f"[yellow][!] {filename} already exists; writing to {target} instead.[/yellow]")
        console.print(f"\n[*] Generating Gene Function Registry YAML draft -> [bold]{target}[/bold]...")
        try:
            with open(target, "x", encoding="utf-8") as f:
                f.write(final_yaml)
        except Exception as e:
            console.print(f"[bold red][!] Error: Failed to write output file {target}: {e}[/bold red]")
            return None
        console.print(f"[bold green][+] Success! Curation draft saved to: {target}[/bold green]")

        console.print("\n=== YAML Curation Document Output ===")
        console.print(Syntax(final_yaml, "yaml", theme="monokai", line_numbers=True))
        console.print("=====================================\n")

        self._debug_msg(f"Running automated JSON Schema validation on '{target}'...")
        is_valid, _ = validate_yaml_file(target, out_console=console, verbose=True, debug=self.debug)
        if not is_valid:
            console.print("[bold yellow][!] Warning: The generated draft has schema validation errors. Please inspect above.[/bold yellow]\n")
        return target


def _clean_pub_name(value) -> Optional[str]:
    """Returns the published gene model name, or None for empty/placeholder values."""
    if not value:
        return None
    value = str(value).strip()
    return None if value.lower() in ("", "~", "null", "none") else value
