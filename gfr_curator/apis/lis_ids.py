"""Choosing one LIS gene identifier when a gene model name matches several assemblies."""
import re
from typing import Iterable, Optional

_GNM_RE = re.compile(r"\.gnm(\d+)\.")
# Assembly versions preferred for GFR records (the registry's soybean records use Wm82 gnm2)
_GNM_PREFERENCE = {2: 0, 4: 1}


def choose_gene_identifier(identifiers: Iterable[str], gene_name: str) -> Optional[str]:
    """
    Picks the identifier to record for a published gene model name. Order of preference:
      1. identifiers ending in exactly '.<gene_name>' (not e.g. '<gene_name>.v4.JE1'),
      2. the Wm82 soybean reference over other cultivars (e.g. Enrei),
      3. assembly gnm2, then gnm4, then any other,
      4. the order the service returned them in.
    """
    candidates = [i for i in identifiers if i]
    if not candidates:
        return None
    suffix = f".{(gene_name or '').strip()}"

    def rank(item):
        index, identifier = item
        gnm = _GNM_RE.search(identifier)
        gnm_rank = _GNM_PREFERENCE.get(int(gnm.group(1)), len(_GNM_PREFERENCE)) if gnm else len(_GNM_PREFERENCE)
        return (not identifier.endswith(suffix), ".Wm82." not in identifier, gnm_rank, index)

    return min(enumerate(candidates), key=rank)[1]
