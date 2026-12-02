import os
import json
import re
import time
from rich.console import Console
from rich.panel import Panel
import litellm
from gfr_curator.errors import LLMError

# Configure LiteLLM defaults
litellm.suppress_debug_info = True
litellm.drop_params = True

console = Console()
err_console = Console(stderr=True)

# Transient provider errors (rate limits, 5xx, dropped connections) are retried with backoff.
# These retries are separate from JSON repair requests, so an outage cannot use up a repair.
DEFAULT_LLM_RETRIES = 3  # override with GFR_LLM_RETRIES
RETRY_BACKOFF_BASE = 2.0  # seconds; doubles each retry
RETRY_BACKOFF_MAX = 30.0
JSON_REPAIR_ATTEMPTS = 1  # follow-up requests asking the model to fix unparseable output
_TRANSIENT_LLM_ERRORS = (
    litellm.RateLimitError,
    litellm.ServiceUnavailableError,
    litellm.InternalServerError,
    litellm.BadGatewayError,
    litellm.APIConnectionError,
)
_RECONFIGURE_HINT = "You can reconfigure your model anytime with: gfr-curate --configure"

def normalize_model_name(model: str) -> str:
    """
    Normalizes model names to include provider prefixes if required by LiteLLM.
    e.g. 'gemini-flash-lite-latest' -> 'gemini/gemini-flash-lite-latest'
    """
    if not model:
        return model
    model = model.strip()
    if model.startswith("gemini-") and "/" not in model:
        return f"gemini/{model}"
    return model

_BACK_MATTER_HEADING_RE = re.compile(
    r"(?im)^[ \t]*(?:\d+(?:\.\d+)*\.?[ \t]+)?(?:references|literature cited|bibliography|"
    r"acknowledgements?|acknowledgments?|author contributions|competing interests|"
    r"conflicts? of interest|data availability|ethics declarations?)[ \t]*$"
)
_METHODS_HEADING_RE = re.compile(
    r"(?im)^[ \t]*(?:\d+(?:\.\d+)*\.?[ \t]+)?(?:online\s+)?(?:materials\s+and\s+)?methods[ \t]*$"
)


def prepare_full_text_excerpt(full_text: str, max_chars: int = 120000) -> str:
    """
    Prepares full-text paper content for the LLM by trimming back-matter sections
    (References, Acknowledgements, etc.) while preserving Methods if it follows
    main-text References (as in Nature-style articles). If still over max_chars,
    preserves both the beginning (Abstract/Intro/early Results) and end (Discussion/Conclusions).
    """
    if not full_text:
        return ""

    text = full_text.strip()
    min_cutoff = int(len(text) * 0.35)
    for match in _BACK_MATTER_HEADING_RE.finditer(text):
        if match.start() < min_cutoff:
            continue
        # Check whether a Methods section appears after this heading (e.g. Nature layout)
        after = text[match.end():]
        methods_match = _METHODS_HEADING_RE.search(after)
        if methods_match and "reference" in match.group(0).lower():
            # Splice out just the mid-document References block, then continue trimming end-matter
            text = text[:match.start()].rstrip() + "\n\n" + after[methods_match.start():].lstrip()
            for tail_match in _BACK_MATTER_HEADING_RE.finditer(text):
                if tail_match.start() >= min_cutoff:
                    text = text[:tail_match.start()].rstrip()
                    break
            break
        text = text[:match.start()].rstrip()
        break

    if len(text) <= max_chars:
        return text

    marker = "\n\n[... middle section truncated for length ...]\n\n"
    usable = max(0, max_chars - len(marker))
    head_len = int(usable * 0.65)
    tail_len = usable - head_len

    head = text[:head_len]
    head_nl = head.rfind("\n")
    if head_nl > int(head_len * 0.8):
        head = head[:head_nl]

    tail = text[-tail_len:] if tail_len > 0 else ""
    tail_nl = tail.find("\n")
    if tail_nl != -1 and tail_nl < int(tail_len * 0.2):
        tail = tail[tail_nl + 1:]

    return f"{head.rstrip()}{marker}{tail.lstrip()}"


def _decode_json_payload(text: str):
    """Attempts to decode a JSON object/array from raw or prose-wrapped LLM output."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.IGNORECASE)
    if fence_match:
        fenced = fence_match.group(1).strip()
        try:
            return json.loads(fenced)
        except json.JSONDecodeError:
            pass

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch in "{[":
            try:
                obj, _ = decoder.raw_decode(text, idx)
                return obj
            except json.JSONDecodeError:
                continue

    raise json.JSONDecodeError("No valid JSON object or array found in LLM response", text, 0)


def parse_llm_json_response(content: str):
    """
    Parses LLM response text into a list of gene record dictionaries.
    Handles JSON objects with array fields (e.g. {"genes": [...]}),
    raw JSON arrays, nested containers, prose wrappers, and markdown code blocks.
    """
    if not content or not content.strip():
        raise ValueError("Received empty response from LLM.")

    data = _decode_json_payload(content.strip())

    def is_gene_dict(d):
        return isinstance(d, dict) and any(k in d for k in ("scientific_name", "gene_symbols", "gene_symbol_long", "traits"))

    records = []
    if isinstance(data, list):
        records = [item for item in data if isinstance(item, dict)]
    elif isinstance(data, dict):
        for key in ("genes", "records", "data", "results", "gene_list", "extracted_genes", "gene_records"):
            if key in data:
                val = data[key]
                if isinstance(val, list):
                    records = [item for item in val if isinstance(item, dict)]
                    break
                elif isinstance(val, dict):
                    records = [item for item in val.values() if isinstance(item, dict)]
                    break

        if not records:
            if is_gene_dict(data):
                records = [data]
            else:
                for v in data.values():
                    if isinstance(v, list) and any(is_gene_dict(x) for x in v):
                        records = [x for x in v if isinstance(x, dict)]
                        break
                    elif is_gene_dict(v):
                        records.append(v)

    valid_records = [r for r in records if is_gene_dict(r)]
    if not valid_records:
        # Check if the LLM explicitly returned an empty array of genes
        if isinstance(data, dict):
            for key in ("genes", "records", "data", "results", "gene_list", "extracted_genes", "gene_records"):
                if key in data and isinstance(data[key], list) and len(data[key]) == 0:
                    return []
        elif isinstance(data, list) and len(data) == 0:
            return []
        raise ValueError(f"LLM response did not contain valid gene records: {content.strip()[:200]}")
    return valid_records

def format_friendly_error(err) -> str:
    """Extracts a clean, human-readable error message from an LLM exception."""
    if not err:
        return "Unknown error"
    if isinstance(err, str):
        raw_msg = err
    else:
        raw_msg = getattr(err, "message", None) or str(err)

    # 1. Try to extract JSON embedded in the error string or error.body
    clean_detail = None
    body = getattr(err, "body", None)
    if isinstance(body, dict):
        err_dict = body.get("error") or body
        if isinstance(err_dict, dict) and "message" in err_dict:
            clean_detail = str(err_dict["message"]).strip()
        elif isinstance(err_dict, str):
            clean_detail = err_dict.strip()

    if not clean_detail:
        start = raw_msg.find("{")
        end = raw_msg.rfind("}")
        if start != -1 and end != -1 and end > start:
            json_str = raw_msg[start:end+1]
            try:
                data = json.loads(json_str)
                if isinstance(data, dict):
                    err_dict = data.get("error") or data
                    if isinstance(err_dict, dict) and "message" in err_dict:
                        clean_detail = str(err_dict["message"]).strip()
                    elif isinstance(err_dict, str):
                        clean_detail = err_dict.strip()
            except Exception:
                pass

    if clean_detail:
        return " ".join(clean_detail.split())

    status_code = getattr(err, "status_code", None)
    err_type_name = type(err).__name__

    # 2. Check for recognized exception types if no JSON detail found
    if "AuthenticationError" in err_type_name or status_code in (401, 403):
        return "Authentication failed. Please verify your API key."
    if "NotFoundError" in err_type_name or status_code == 404:
        return "Model not found or is no longer available."
    if "ServiceUnavailableError" in err_type_name or status_code == 503:
        return "The model provider is temporarily unavailable or experiencing high demand."
    if "RateLimitError" in err_type_name or status_code == 429:
        return "Rate limit or quota exceeded. Please try again later."
    if "APIConnectionError" in err_type_name or "Timeout" in err_type_name:
        return "Connection failed or timed out. Please check your network connection."

    # 3. Strip technical prefixes from the raw string
    cleaned = raw_msg
    cleaned = re.sub(r"^(?:litellm\.|openai\.|anthropic\.)?[A-Za-z0-9_]+(?:Error|Exception):\s*", "", cleaned)
    cleaned = re.sub(r"^[A-Za-z0-9_]+Exception\s*-\s*", "", cleaned)
    return " ".join(cleaned.strip().split())

def _resolve_llm_timeout(timeout: int = None) -> int:
    if timeout is not None and timeout > 0:
        return int(timeout)
    env_val = os.environ.get("GFR_LLM_TIMEOUT") or os.environ.get("LLM_TIMEOUT")
    if env_val:
        try:
            parsed = int(env_val)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return 300


def _resolve_llm_retries() -> int:
    env_val = os.environ.get("GFR_LLM_RETRIES")
    if env_val:
        try:
            return max(0, int(env_val))
        except ValueError:
            pass
    return DEFAULT_LLM_RETRIES


def query_llm(
    abstract: str,
    api_key: str = None,
    model: str = None,
    full_text: str = None,
    debug: bool = False,
    timeout: int = None,
):
    """
    Queries LLM to extract gene function information from a scientific paper abstract
    and optional full-text excerpts. Supports automatic retries and JSON self-repair.
    """
    capped_body = prepare_full_text_excerpt(full_text) if full_text else ""

    clean_abstract = (abstract or "").strip()
    if clean_abstract and capped_body:
        paper_content = f"Scientific Paper Abstract:\n{clean_abstract}\n\nAdditional Full-Text Excerpts:\n{capped_body}"
    elif clean_abstract:
        paper_content = f"Scientific Paper Abstract:\n{clean_abstract}"
    elif capped_body:
        paper_content = f"Scientific Paper Full-Text:\n{capped_body}"
    else:
        paper_content = "Scientific Paper Content: None provided."

    prompt = f"""You are an expert biocurator for the Legume Information System (LIS). Your task is to extract gene function information from the provided scientific paper text and output a structured JSON object matching the LIS Gene Function Registry schema.

{paper_content}

Curation Scope Rules:
- Include ONLY the focal genes that are functionally characterized, genetically mapped, mutated, or experimentally tested in THIS study.
- Do NOT include background genes merely listed in RNA-seq/DEG tables, co-expression lists, unvalidated GWAS/QTL candidate lists, orthologs from other species mentioned only for comparison, or PCR/housekeeping reference genes.
- Every gene entry MUST have at least one valid short gene symbol in "gene_symbols" (never empty).
- Return {{"genes": []}} ONLY if the publication is a review, genome assembly, or methodology that characterizes no specific gene functions.

Please extract the following information and output it as a valid JSON object with a "genes" array containing one object for EACH focal gene characterized in the paper:

{{
  "genes": [
    {{
      "scientific_name": "scientific name of the plant species studied, e.g. Glycine max",
      "classical_locus": "any classical locus name if mentioned, otherwise null",
      "gene_symbols": ["list of short gene symbols for THIS specific gene, each prefixed with the 2-letter Genus+species code (e.g. Gm for Glycine max, Ah for Arachis hypogaea, Mt for Medicago truncatula) and containing NO spaces, e.g. GmCIF1, GmRIN1, GmRj2; never include full protein names or spaces"],
      "gene_symbol_long": "the long-hand version of the main gene symbol acronym, e.g. Cell Wall Invertase Inhibitor 1",
      "gene_model_pub_name": "the gene model name as listed in the publication (e.g., Glyma02g17170 or Glyma.17G036300)",
      "confidence": "an integer from 2 to 5 showing how strong the evidence is:
                    5 - High confidence (gene functional validation with stable transgenic lines)
                    4 - Medium-High (functional validation with transient expression, e.g. RNAi transient or VIGS, or heterologous expression with strong in vitro proof)
                    3 - Medium (in vitro enzyme activity only, or genetic mapping with tight linkage)
                    2 - Medium-Low (gene expression correlates with trait, or mutant phenotype described in other species only)",
      "comments": ["list of 1-3 comments briefly describing THIS gene's function, regulation, and interactors"],
      "phenotype_synopsis": "concise 1-2 sentence synopsis of the phenotype for THIS gene (MUST be under 500 characters)",
      "traits": ["list of key trait keywords to lookup for THIS gene, e.g. ['seed weight', 'sucrose metabolism']"],
      "curation_notes": "brief notes on evidence from the text supporting this gene model, confidence score, and traits"
    }}
  ]
}}

Make sure your response contains ONLY valid JSON without markdown formatting or any extra conversational text.
"""
    env_model = os.environ.get("LLM_MODEL") or os.environ.get("GFR_MODEL") or os.environ.get("GEMINI_MODEL")
    target_model = normalize_model_name(model or env_model)

    if not target_model:
        raise LLMError(
            "No LLM model configured.",
            hint="Specify a model with --model or run: gfr-curate --configure",
        )

    effective_timeout = _resolve_llm_timeout(timeout)

    if debug:
        console.print(Panel(
            f"[bold]Target Model:[/bold] {target_model}\n"
            f"[bold]Timeout:[/bold] {effective_timeout}s\n"
            f"[bold]Abstract Size:[/bold] {len(clean_abstract):,} chars\n"
            f"[bold]Full Text Excerpt Size:[/bold] {len(capped_body):,} chars\n"
            f"[bold]Total Prompt Size:[/bold] {len(prompt):,} chars",
            title="[bold yellow]Debug: LLM Prompt Context[/bold yellow]",
            border_style="yellow",
            expand=False
        ))

    # Set provider-specific env var if needed for LiteLLM
    if api_key:
        if target_model.startswith("openrouter/") or api_key.startswith("sk-or-"):
            if not os.environ.get("OPENROUTER_API_KEY"):
                os.environ["OPENROUTER_API_KEY"] = api_key

    print(f"[*] Contacting LLM ({target_model})...")
    messages = [{"role": "user", "content": prompt}]
    kwargs = {
        "model": target_model,
        "response_format": {"type": "json_object"},
        "timeout": effective_timeout,
    }
    if api_key:
        kwargs["api_key"] = api_key

    for repair_attempt in range(JSON_REPAIR_ATTEMPTS + 1):
        t0 = time.time()
        response = _completion_with_retries(target_model, messages=messages, **kwargs)
        elapsed = time.time() - t0

        first_choice = response.choices[0] if getattr(response, "choices", None) else None
        msg = getattr(first_choice, "message", None) if first_choice else None
        content = (getattr(msg, "content", "") if msg else "") or ""

        if debug:
            _debug_response(response, msg, content, elapsed)

        try:
            parsed = parse_llm_json_response(content)
        except ValueError as e:  # includes json.JSONDecodeError
            friendly_err = format_friendly_error(e)
            if repair_attempt >= JSON_REPAIR_ATTEMPTS:
                raise LLMError(
                    f"{target_model} did not return usable JSON gene records after "
                    f"{JSON_REPAIR_ATTEMPTS + 1} attempts: {friendly_err}",
                    hint=_RECONFIGURE_HINT,
                ) from e
            err_console.print(f"[bold yellow][-] Invalid JSON from {target_model} ({friendly_err}). Requesting repair...[/bold yellow]")
            if content:
                messages.append({"role": "assistant", "content": content})
            messages.append({
                "role": "user",
                "content": (
                    f"Your previous response could not be parsed as valid JSON gene records ({friendly_err}). "
                    'Return ONLY a valid JSON object with a "genes" array matching the schema, with no extra text or markdown.'
                ),
            })
            continue

        if debug:
            console.print(f"[dim yellow][DEBUG] Successfully parsed {len(parsed)} gene record(s) from LLM output.[/dim yellow]")
        return parsed


def _completion_with_retries(target_model: str, **kwargs):
    """
    Calls litellm.completion, retrying only transient provider errors (rate limits, 5xx,
    dropped connections) with exponential backoff. Timeouts, authentication and other
    request errors are not retried. Raises LLMError when the request cannot succeed.
    """
    retries = _resolve_llm_retries()
    for attempt in range(retries + 1):
        try:
            return litellm.completion(**kwargs)
        except Exception as e:
            friendly_err = format_friendly_error(e)
            if _is_transient_llm_error(e) and attempt < retries:
                wait_time = min(RETRY_BACKOFF_BASE * (2 ** attempt), RETRY_BACKOFF_MAX)
                err_console.print(
                    f"[bold yellow][-] LLM error ({target_model}): {friendly_err}. "
                    f"Retrying in {wait_time:g}s ({attempt + 1}/{retries})...[/bold yellow]"
                )
                time.sleep(wait_time)
                continue
            hint = _RECONFIGURE_HINT
            if isinstance(e, litellm.Timeout):
                hint = "Raise the limit with --llm-timeout SECS or GFR_LLM_TIMEOUT, or choose a faster model."
            raise LLMError(f"LLM request failed for {target_model}: {friendly_err}", hint=hint) from e


def _is_transient_llm_error(err: Exception) -> bool:
    if isinstance(err, litellm.Timeout):
        return False
    return isinstance(err, _TRANSIENT_LLM_ERRORS)


def _debug_response(response, msg, content: str, elapsed: float):
    usage = getattr(response, "usage", None)
    usage_info = ""
    if usage:
        prompt_toks = getattr(usage, "prompt_tokens", None)
        comp_toks = getattr(usage, "completion_tokens", None)
        tot_toks = getattr(usage, "total_tokens", None)
        details = getattr(usage, "completion_tokens_details", None)
        reasoning_toks = getattr(details, "reasoning_tokens", None) if details else None
        usage_info = f" | Tokens: prompt={prompt_toks}, completion={comp_toks}, total={tot_toks}"
        if reasoning_toks:
            usage_info += f", reasoning={reasoning_toks}"
    console.print(f"[dim yellow][DEBUG] LLM response received in {elapsed:.2f}s{usage_info}[/dim yellow]")

    # Inspect for native reasoning tokens (DeepSeek-R1, Gemini Thinking, Claude, o1/o3)
    native_reasoning = getattr(msg, "reasoning_content", None) or getattr(msg, "thought", None)
    if isinstance(native_reasoning, str) and native_reasoning.strip():
        console.print(Panel(
            native_reasoning.strip(),
            title="[bold cyan]Debug: Model Reasoning Output[/bold cyan]",
            border_style="cyan",
            expand=False
        ))

    raw_preview = content.strip()
    if len(raw_preview) > 800:
        raw_preview = raw_preview[:800] + "\n... [truncated preview]"
    console.print(Panel(
        raw_preview,
        title="[bold yellow]Debug: Raw JSON Response[/bold yellow]",
        border_style="yellow",
        expand=False
    ))
