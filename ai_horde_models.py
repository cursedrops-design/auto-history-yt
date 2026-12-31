"""Allowlisted free AI Horde image models with commercial-use-compatible licenses.

The Horde's worker pool is volunteer-operated, so availability changes by run.
Only explicitly approved model families are selected; adult/unknown families
are excluded. Apache-2.0 models are preferred, with OpenRAIL models as a
secondary fallback subject to their published use restrictions.
"""

import re

# The model references publish Flux.1-Schnell and Z-Image-Turbo under
# Apache-2.0, and the named Stable Diffusion families under OpenRAIL.
# Do not widen this list to arbitrary community models.
_APPROVED_MARKERS = (
    "flux.1-schnell",
    "z-image-turbo",
    "stable_diffusion",
    "albedobase xl (sdxl)",
    "dreamshaper",
    "icbinp",
)
_EXCLUDED_NAME_MARKERS = (
    "nsfw",
    "adult",
    "hentai",
    "pony",
    "furry",
    "waifu",
    "inpainting",
)


def _worker_count(row):
    try:
        return max(int(row.get("count") or 0), int(row.get("workers") or 0))
    except (TypeError, ValueError):
        return 0


def select_ai_horde_models(model_rows):
    """Return active, allowlisted, non-adult model names in API order."""
    if isinstance(model_rows, dict):
        model_rows = model_rows.get("models") or model_rows.get("results") or []
    if not isinstance(model_rows, list):
        return []

    selected = []
    seen = set()
    for row in model_rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        normalized = re.sub(r"\\s+", " ", name.casefold()).strip()
        if not name or not normalized or normalized in seen:
            continue
        if _worker_count(row) <= 0:
            continue
        if any(marker in normalized for marker in _EXCLUDED_NAME_MARKERS):
            continue
        # The API's nsfw flag is optional; when present, fail closed.
        nsfw = row.get("nsfw", False)
        if nsfw is True or str(nsfw).strip().casefold() in {"1", "true", "yes"}:
            continue
        if any(marker in normalized for marker in _APPROVED_MARKERS):
            selected.append(name)
            seen.add(normalized)
    return selected
