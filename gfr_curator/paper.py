"""Publication metadata shared by the metadata fetchers, the curator and the YAML generator."""
import re
from dataclasses import dataclass, field, fields
from typing import List, Optional

# Lowercase name particles that belong to a surname ("van der Berg", "da Silva", "De la Cruz")
_SURNAME_PARTICLES = {
    "van", "von", "der", "den", "de", "del", "della", "di", "da", "das", "dos", "du",
    "la", "le", "lo", "ten", "ter", "bin", "al", "el", "st", "st.",
}
# Trailing initials in "Surname Initials" style ("Tang J", "van der Berg AB", "Smith J.-P.")
_INITIALS_RE = re.compile(r"^(?:[A-Z]{1,4}|(?:[A-Z]\.-?){1,4})$")

PLACEHOLDER_AUTHOR = "Author"
PLACEHOLDER_YEAR = "YEAR"


def surname_from_name(name: str) -> Optional[str]:
    """
    Extracts the surname from an author name in either of the common formats:
      - "Surname Initials" (Europe PMC / PubMed): "van der Berg A" -> "van der Berg"
      - "Given Names Surname" (OpenAlex):          "Jan van der Berg" -> "van der Berg"
    """
    tokens = (name or "").strip().rstrip(",").split()
    if not tokens:
        return None
    if len(tokens) == 1:
        return tokens[0]
    if _INITIALS_RE.match(tokens[-1]):
        return " ".join(tokens[:-1])
    # Given-name-first: take the last token plus any particles directly before it
    start = len(tokens) - 1
    while start > 1 and tokens[start - 1].lower() in _SURNAME_PARTICLES:
        start -= 1
    return " ".join(tokens[start:])


def _parse_year(value) -> Optional[int]:
    if value is None:
        return None
    m = re.search(r"\b(1[89]\d\d|20\d\d)\b", str(value))
    return int(m.group(1)) if m else None


@dataclass
class PaperMeta:
    """Publication metadata. Missing values are None (or empty), never placeholder strings."""
    doi: Optional[str] = None
    pmid: Optional[str] = None
    title: Optional[str] = None
    journal: Optional[str] = None
    year: Optional[int] = None
    authors: List[str] = field(default_factory=list)  # surnames, in author order
    abstract: str = ""

    def __post_init__(self):
        self.year = _parse_year(self.year)
        self.pmid = str(self.pmid).strip() if self.pmid and str(self.pmid).strip().isdigit() else None
        self.authors = [a for a in (self.authors or []) if a]

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "PaperMeta":
        data = data or {}
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})

    @property
    def first_author(self) -> Optional[str]:
        return self.authors[0] if self.authors else None

    @property
    def citation(self) -> str:
        """
        Citation string matching the GFR schema patterns:
        'Author, Author et al., YEAR', 'Author, Author, YEAR', or 'Author, YEAR'.
        """
        year = self.year or PLACEHOLDER_YEAR
        a = self.authors
        if len(a) >= 3:
            return f"{a[0]}, {a[1]} et al., {year}"
        if len(a) == 2:
            return f"{a[0]}, {a[1]}, {year}"
        return f"{a[0] if a else PLACEHOLDER_AUTHOR}, {year}"

    def fill_missing_from(self, other: Optional["PaperMeta"]) -> List[str]:
        """Copies fields that are missing here from `other`. Returns the names of the filled fields."""
        if other is None:
            return []
        filled = []
        for f in fields(self):
            if f.name == "doi":
                continue
            if not getattr(self, f.name) and getattr(other, f.name):
                setattr(self, f.name, getattr(other, f.name))
                filled.append(f.name)
        return filled
