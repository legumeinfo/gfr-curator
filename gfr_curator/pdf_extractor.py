import logging
import os
import re
import shutil
import subprocess
import unicodedata
from typing import Optional

logger = logging.getLogger(__name__)

PDFTOTEXT_TIMEOUT = 60  # seconds; a malformed PDF can otherwise hang pdftotext

_DOI_RE = re.compile(
    r'(https?://(?:dx\.)?doi\.org/|\bdoi:?\s*)?(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)',
    re.IGNORECASE,
)
_REFERENCES_HEADING_RE = re.compile(r"(?im)^[ \t]*(?:\d+\.?[ \t]+)?(?:references|literature cited|bibliography)[ \t]*$")


def _run_pdftotext(pdf_path: str, max_pages: Optional[int] = None) -> Optional[str]:
    """Runs pdftotext if installed. Returns its text, or None if unavailable, failed or timed out."""
    if not shutil.which("pdftotext"):
        return None
    cmd = ["pdftotext"]
    if max_pages:
        cmd += ["-l", str(max_pages)]
    cmd += [pdf_path, "-"]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=PDFTOTEXT_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning("pdftotext timed out after %ss on %s; falling back to pypdf", PDFTOTEXT_TIMEOUT, pdf_path)
        return None
    except Exception as e:
        logger.debug(f"pdftotext execution failed: {e}")
        return None
    return result.stdout if result.returncode == 0 else None


def _run_pypdf(pdf_path: str, max_pages: Optional[int] = None) -> Optional[str]:
    try:
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        pages = reader.pages if not max_pages else reader.pages[:max_pages]
        return "\n\n".join(page.extract_text() or "" for page in pages)
    except ImportError:
        return None
    except Exception as e:
        logger.debug(f"pypdf extraction failed: {e}")
        return None


def extract_text_from_pdf(pdf_path: str) -> str:
    """
    Extracts plain text content from a local PDF file.
    Prefers pdftotext (poppler-utils) if available for speed and layout fidelity;
    falls back to pypdf.
    """
    if not os.path.isfile(pdf_path):
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    text = _run_pdftotext(pdf_path)
    if text and len(text.strip()) > 50:
        return text.strip()

    text = _run_pypdf(pdf_path)
    if text and text.strip():
        return text.strip()

    if not shutil.which("pdftotext"):
        raise RuntimeError(
            "Could not extract text from PDF. Please install 'pypdf' (pip install pypdf) "
            "or 'pdftotext' (poppler-utils)."
        )
    raise ValueError(f"No extractable text found in PDF: '{pdf_path}'. The file may be image-only/scanned.")


def _clean_doi(candidate: str) -> str:
    candidate = candidate.rstrip(".,;:'\"[]{}")
    # Drop closing parentheses that have no opening partner, e.g. "(doi:10.1/abc)"
    while candidate.endswith(")") and candidate.count(")") > candidate.count("("):
        candidate = candidate[:-1].rstrip(".,;:")
    return candidate


def find_article_doi(text: str) -> Optional[str]:
    """
    Picks the article's own DOI out of the text of a paper's first pages.
    Publishers print the article DOI in headers/footers, so it usually repeats; cited
    papers' DOIs appear once, typically in the reference list. Preference order:
      1. the DOI that occurs most often,
      2. DOIs written with a 'doi:' / 'doi.org/' prefix,
      3. the earliest occurrence.
    DOIs after a References heading are ignored when any appear before it.
    """
    if not text:
        return None
    refs = _REFERENCES_HEADING_RE.search(text)
    refs_start = refs.start() if refs else len(text)

    stats = {}  # lower-case DOI -> [original, count, prefixed, first_pos]
    for m in _DOI_RE.finditer(text):
        doi = _clean_doi(m.group(2))
        prefix, suffix = doi.split("/", 1)
        if len(suffix) < 2:
            continue
        entry = stats.setdefault(doi.lower(), [doi, 0, False, m.start()])
        entry[1] += 1
        entry[2] = entry[2] or bool(m.group(1))

    if not stats:
        return None
    before_refs = {k: v for k, v in stats.items() if v[3] < refs_start}
    pool = before_refs or stats
    best = min(pool.values(), key=lambda e: (-e[1], not e[2], e[3]))
    return best[0]


def extract_doi_from_pdf(pdf_path: str, max_pages: int = 5) -> Optional[str]:
    """
    Inspects the initial pages of a PDF to automatically detect a publication DOI.
    Returns the cleaned DOI string if found, otherwise None.
    """
    if not os.path.isfile(pdf_path):
        return None
    text = _run_pdftotext(pdf_path, max_pages=max_pages) or _run_pypdf(pdf_path, max_pages=max_pages)
    return find_article_doi(text or "")


def _words(text: str) -> list:
    normalized = unicodedata.normalize("NFKC", re.sub(r"<[^>]+>", " ", text or "")).lower()
    return re.findall(r"[a-z0-9]+", normalized)


def title_appears_in_text(title: str, text: str, threshold: float = 0.8, search_chars: int = 30000) -> Optional[bool]:
    """
    Whether a paper title appears in (the start of) a document's text: True if at least
    `threshold` of the title's words occur there. None when the title is too short to tell.
    """
    title_words = [w for w in _words(title) if len(w) > 2]
    if len(title_words) < 3:
        return None
    body = set(_words(text[:search_chars]))
    return sum(w in body for w in title_words) / len(title_words) >= threshold
