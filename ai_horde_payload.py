"""Helpers for constructing AI Horde-compatible image dimensions."""


def normalize_horde_dimensions(width, height, multiple=64):
    """Round positive image dimensions up to the next API-supported multiple."""
    try:
        width = int(width)
        height = int(height)
        multiple = int(multiple)
    except (TypeError, ValueError) as exc:
        raise ValueError("Image dimensions and alignment multiple must be integers.") from exc
    if width <= 0 or height <= 0 or multiple <= 0:
        raise ValueError("Image dimensions and alignment multiple must be positive.")

    def align(value):
        return max(multiple, ((value + multiple - 1) // multiple) * multiple)

    return align(width), align(height)
