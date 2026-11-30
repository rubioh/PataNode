"""Colour palette of the Squircles scene, editable from the node's window.

The terraces are coloured by a cosine palette (Inigo Quilez's form):

    colour(t) = a + b * cos(2 pi (c t + d * 0.1))

then rotated around the grey axis by hue_shift degrees. The defaults are the
original shader's palette, uploaded bit-for-bit (d keeps its 0.1 factor in
the shader for that reason).

A palette is a plain dict, so a scene file stores it as-is:

    {"a": [r, g, b], "b": [...], "c": [...], "d": [...], "hue_shift": 0.0}
"""

import math

import numpy as np

COEFFICIENTS = ("a", "b", "c", "d")

DEFAULT_PALETTE = {
    "a": [0.204, 0.396, 0.643],
    "b": [0.361, 0.208, 0.400],
    "c": [1.0, 1.0, 1.0],
    "d": [0.306, 0.604, 0.024],
    "hue_shift": 0.0,
}


def default_palette():
    return {
        key: list(value) if isinstance(value, list) else value
        for key, value in DEFAULT_PALETTE.items()
    }


def sanitize_palette(palette):
    """A palette from a scene file, falling back to the default for anything
    missing or malformed instead of failing the whole load."""
    clean = default_palette()
    if not isinstance(palette, dict):
        return clean
    for key in COEFFICIENTS:
        try:
            values = [float(v) for v in palette[key]]
        except (KeyError, TypeError, ValueError):
            continue
        if len(values) == 3 and all(math.isfinite(v) for v in values):
            clean[key] = values
    try:
        hue = float(palette["hue_shift"])
        if math.isfinite(hue):
            clean["hue_shift"] = hue
    except (KeyError, TypeError, ValueError):
        pass
    return clean


def hue_rotate(rgb, degrees):
    """Rotate colours (..., 3) around the grey axis, as the shader does."""
    angle = math.radians(degrees)
    k = np.full(3, 1 / math.sqrt(3))
    rgb = np.asarray(rgb, dtype=np.float64)
    return (
        rgb * math.cos(angle)
        + np.cross(k, rgb) * math.sin(angle)
        + k * (rgb @ k)[..., None] * (1 - math.cos(angle))
    )


def palette_colors(palette, t):
    """The palette's colours at positions t (1-D array), as (len(t), 3),
    unclamped. Matches the shader, for the window's preview strip."""
    t = np.asarray(t, dtype=np.float64)[:, None]
    a, b, c, d = (np.asarray(palette[key]) for key in COEFFICIENTS)
    rgb = a + b * np.cos(2 * math.pi * (c * t + d * 0.1))
    if palette["hue_shift"]:
        rgb = hue_rotate(rgb, palette["hue_shift"])
    return rgb
