from __future__ import annotations

import math

import numpy as np


def kelvin_to_srgb_unit(kelvin: float) -> tuple[float, float, float]:
    """Converts color temperature (1000K-12000K) to normalized sRGB [0.0, 1.0]."""
    temp = max(1000.0, min(12000.0, float(kelvin))) / 100.0
    if temp <= 66.0:
        r = 255.0
        g = 99.4708025861 * math.log(temp) - 161.1195681661
        b = 0.0 if temp <= 19.0 else 138.5177312231 * math.log(temp - 10.0) - 305.0447927307
    else:
        r = 329.698727446 * ((temp - 60.0) ** -0.1332047592)
        g = 288.1221695283 * ((temp - 60.0) ** -0.0755148492)
        b = 255.0
    return (
        max(0.0, min(1.0, r / 255.0)),
        max(0.0, min(1.0, g / 255.0)),
        max(0.0, min(1.0, b / 255.0)),
    )


def estimate_kelvin_from_rgb(
    rgb: tuple[int, int, int],
    min_k: int = 2000,
    max_k: int = 6500,
) -> int:
    """Approximates correlated color temperature for non-RGB CCT bulbs."""
    r, g, b = rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
    warmth = max(-1.0, min(1.0, (b - r) / max(0.15, r + g + b)))
    ratio = 0.5 + 0.5 * warmth
    return int(round(min_k + ratio * (max_k - min_k)))


def srgb_to_linear(arr: np.ndarray) -> np.ndarray:
    """Converts normalized sRGB [0..1] array to linear RGB float32 array."""
    clipped = np.clip(arr, 0.0, None)
    return np.asarray(
        np.where(clipped <= 0.04045, clipped / 12.92, ((clipped + 0.055) / 1.055) ** 2.4),
        dtype=np.float32,
    )


def linear_to_srgb(arr: np.ndarray) -> np.ndarray:
    """Converts linear RGB array to normalized sRGB [0..1] float32 array."""
    clipped = np.clip(arr, 0.0, 1.0)
    return np.asarray(
        np.where(
            clipped <= 0.0031308,
            clipped * 12.92,
            1.055 * (clipped ** (1.0 / 2.4)) - 0.055,
        ),
        dtype=np.float32,
    )


def linear_to_srgb_scalar(c: float) -> float:
    """Converts a single linear RGB component to normalized sRGB [0..1]."""
    if c <= 0.0031308:
        return float(12.92 * max(0.0, c))
    return float(1.055 * (min(1.0, c) ** (1.0 / 2.4)) - 0.055)


def linear_to_oklab_vec(rgb_lin: np.ndarray) -> np.ndarray:
    """Converts a 3-element linear RGB vector to Oklab (L, a, b) float32 vector."""
    r, g, b = float(rgb_lin[0]), float(rgb_lin[1]), float(rgb_lin[2])
    l_val = max(0.0, 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    m_val = max(0.0, 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    s_val = max(0.0, 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)

    l_ = math.copysign(abs(l_val) ** (1.0 / 3.0), l_val)
    m_ = math.copysign(abs(m_val) ** (1.0 / 3.0), m_val)
    s_ = math.copysign(abs(s_val) ** (1.0 / 3.0), s_val)

    return np.array(
        [
            0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_,
        ],
        dtype=np.float32,
    )


def oklab_to_linear_scalar(
    l_light: float, a_val: float, b_val: float
) -> tuple[float, float, float]:
    """Converts scalar Oklab (L, a, b) to unclamped linear RGB (r, g, b)."""
    l_ = l_light + 0.3963377774 * a_val + 0.2158037573 * b_val
    m_ = l_light - 0.1055613458 * a_val - 0.0638541728 * b_val
    s_ = l_light - 0.0894841775 * a_val - 1.2914855480 * b_val

    l_lin = l_ * l_ * l_
    m_lin = m_ * m_ * m_
    s_lin = s_ * s_ * s_

    r = +4.0767416621 * l_lin - 3.3077115913 * m_lin + 0.2309699292 * s_lin
    g = -1.2684380046 * l_lin + 2.6097574011 * m_lin - 0.3413193965 * s_lin
    b = -0.0041960863 * l_lin - 0.7034186147 * m_lin + 1.7076147010 * s_lin
    return r, g, b


def oklab_to_linear_vec(lab: np.ndarray) -> np.ndarray:
    """Converts a 3-element Oklab vector to clamped [0..1] linear RGB float32 vector."""
    r, g, b = oklab_to_linear_scalar(float(lab[0]), float(lab[1]), float(lab[2]))
    return np.asarray(np.clip(np.array([r, g, b], dtype=np.float32), 0.0, 1.0), dtype=np.float32)


def srgb01_array_to_oklab(
    rgb01: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized conversion of an (..., 3) sRGB [0..1] array into (L, a, b) arrays."""
    lin = srgb_to_linear(rgb01)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]

    l_val = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m_val = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s_val = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b

    l_ = np.cbrt(np.maximum(0.0, l_val))
    m_ = np.cbrt(np.maximum(0.0, m_val))
    s_ = np.cbrt(np.maximum(0.0, s_val))

    l_out = np.asarray(0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_, dtype=np.float32)
    a_out = np.asarray(1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_, dtype=np.float32)
    b_out = np.asarray(0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_, dtype=np.float32)
    return l_out, a_out, b_out


def srgb_u8_to_linear_vec(rgb_u8: tuple[int, int, int]) -> np.ndarray:
    arr = np.array(rgb_u8, dtype=np.float32) / 255.0
    return srgb_to_linear(arr)


def linear_vec_to_srgb_u8(lin: np.ndarray) -> tuple[int, int, int]:
    srgb = linear_to_srgb(lin)
    return (
        int(np.clip(round(float(srgb[0]) * 255.0), 0, 255)),
        int(np.clip(round(float(srgb[1]) * 255.0), 0, 255)),
        int(np.clip(round(float(srgb[2]) * 255.0), 0, 255)),
    )


def lerp_oklab_u8(
    c1: tuple[int, int, int], c2: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    """Perceptually uniform Oklab linear interpolation between two 8-bit sRGB colors."""
    weight = max(0.0, min(1.0, float(t)))
    lab1 = linear_to_oklab_vec(srgb_u8_to_linear_vec(c1))
    lab2 = linear_to_oklab_vec(srgb_u8_to_linear_vec(c2))
    mixed = np.asarray((1.0 - weight) * lab1 + weight * lab2, dtype=np.float32)
    return linear_vec_to_srgb_u8(oklab_to_linear_vec(mixed))
