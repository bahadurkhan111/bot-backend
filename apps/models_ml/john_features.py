"""
Gematria features for John's retrained models.

The models in ml_models/ were trained on John's Gematrinator export
("New Data - 3-10-2025"), so a team name has to be scored with the same
ciphers before the models see it. These tables match that data; the older
calculators in apps/calculators differ for Reduction, Reverse Reduction,
Latin, Satanic and Fibonacci, so they are not used here.

Numbers in the text (for example "76ers") add their value to every cipher,
the way Gematrinator scores them.
"""
import re
from typing import Dict

import pandas as pd

# Column order the models were trained with (scripts/train_john_models.py)
FEATURE_COLUMNS = [
    'Ordinal', 'Reduction', 'Reverse', 'Reverse Reduction', 'Latin',
    'Reverse Sumerian', 'Satanic', 'Reverse Satanic', 'BibleStudy',
    'Trigonal', 'Fibonacci', 'Reverse Primes', 'Reverse Trigonal', 'Chaldean',
]
TARGET = 'Sumerian'

_PRIMES = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61,
           67, 71, 73, 79, 83, 89, 97, 101]
_LATIN = dict(zip('abcdefghijklmnopqrstuvwxyz',
                  [1, 2, 3, 4, 5, 6, 7, 8, 9, 600, 10, 20, 30, 40, 50, 60, 70, 80,
                   90, 100, 200, 700, 900, 300, 400, 500]))
_FIBONACCI = dict(zip('abcdefghijklmnopqrstuvwxyz',
                      [1, 1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233,
                       233, 144, 89, 55, 34, 21, 13, 8, 5, 3, 2, 1, 1]))
_CHALDEAN = {
    'a': 1, 'i': 1, 'j': 1, 'q': 1, 'y': 1,
    'b': 2, 'k': 2, 'r': 2,
    'c': 3, 'g': 3, 'l': 3, 's': 3,
    'd': 4, 'm': 4, 't': 4,
    'e': 5, 'h': 5, 'n': 5, 'x': 5,
    'u': 6, 'v': 6, 'w': 6,
    'o': 7, 'z': 7,
    'f': 8, 'p': 8,
}


def _reduce(n: int) -> int:
    return 1 + (n - 1) % 9


def _letter_values(ch: str) -> Dict[str, int]:
    p = ord(ch) - ord('a') + 1
    r = 27 - p
    return {
        'Ordinal': p,
        'Reduction': _reduce(p),
        'Reverse': r,
        'Reverse Reduction': _reduce(r),
        'Latin': _LATIN[ch],
        'Sumerian': 6 * p,
        'Reverse Sumerian': 6 * r,
        'Satanic': p + 35,
        'Reverse Satanic': r + 35,
        'BibleStudy': _PRIMES[p - 1],
        'Trigonal': p * (p + 1) // 2,
        'Fibonacci': _FIBONACCI[ch],
        'Reverse Primes': _PRIMES[r - 1],
        'Reverse Trigonal': r * (r + 1) // 2,
        'Chaldean': _CHALDEAN[ch],
    }


def gematria_features(text: str) -> Dict[str, int]:
    """All 14 feature values plus the Sumerian target for one piece of text."""
    totals = {name: 0 for name in FEATURE_COLUMNS + [TARGET]}
    for ch in (text or '').lower():
        if 'a' <= ch <= 'z':
            for name, value in _letter_values(ch).items():
                totals[name] += value
    number_total = sum(int(n) for n in re.findall(r'\d+', text or ''))
    if number_total:
        for name in totals:
            totals[name] += number_total
    return totals


def feature_frame(*texts: str) -> pd.DataFrame:
    """One row per text, with the column names and order the models expect."""
    return pd.DataFrame([gematria_features(t) for t in texts])[FEATURE_COLUMNS]


DEFAULT_L = 6.32


def l_from_linear(linear_value, transform: str = 'ln') -> float:
    """
    Turn the linear model's predicted Sumerian value into L for the formula.

    John's notebook takes ln() of each model's prediction, and the formula's
    long-standing example L = 6.32 is ln(556), a typical Sumerian value, so
    L = ln(prediction) by default. Set ML_L_TRANSFORM=raw to use the value as is.
    Falls back to 6.32 when the model gave nothing usable.
    """
    import math
    try:
        value = float(linear_value or 0)
    except (TypeError, ValueError):
        return DEFAULT_L
    if transform == 'raw':
        return value if value else DEFAULT_L
    return math.log(value) if value > 1 else DEFAULT_L
