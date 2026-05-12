"""
Natural Square Scientific Forecasting Instrument (NSSFI) — JARRET ENTERPRISES

The NSSFI is a circular numerological forecasting instrument with:
  - Outer ring: 12 zodiac signs (months)
  - Inner concentric rings: day-of-month markers (1-31)
  - Center grid: the Natural Square lookup matrix

Usage in the prediction formula (optional modifier):
  T = ((Base_Number + L + Date_Digit_Sum + NSSFI_Value) / 2) × 4

The Natural Square is built on the Lo Shu magic square principle:
  4  9  2
  3  5  7
  8  1  6

Every row, column, and diagonal sums to 15.
This 3×3 seed is extended to cover all 12 months × 31 days by tiling and
scaling according to the numerological reduction of each date position.

NSSFI_GRID[month][day] → integer modifier value (typically 1–9, scaled by position).
"""

from datetime import date
from typing import Optional


# Lo Shu Natural Square seed (3×3)
# Rows indexed 0-2, columns 0-2
LO_SHU = [
    [4, 9, 2],
    [3, 5, 7],
    [8, 1, 6],
]

# Extended Lo Shu for 9 positions (flattened, 1-indexed positions 1-9)
# Position in Lo Shu spiral reading order:
#   5 is center, 2/8 top-bottom, 4/6 left-right, 1/3/7/9 corners
LO_SHU_BY_POSITION = {
    1: 4, 2: 9, 3: 2,
    4: 3, 5: 5, 6: 7,
    7: 8, 8: 1, 9: 6,
}

# The 12 zodiac sign positions and their natural square multipliers
# Outer ring of the NSSFI instrument (clockwise from Capricorn at top)
ZODIAC_MULTIPLIERS = {
    1:  1,   # Capricorn  (Dec 22 – Jan 19)
    2:  2,   # Aquarius   (Jan 20 – Feb 18)
    3:  3,   # Pisces     (Feb 19 – Mar 20)
    4:  4,   # Aries      (Mar 21 – Apr 19)
    5:  5,   # Taurus     (Apr 20 – May 20)
    6:  6,   # Gemini     (May 21 – Jun 20)
    7:  7,   # Cancer     (Jun 21 – Jul 22)
    8:  8,   # Leo        (Jul 23 – Aug 22)
    9:  9,   # Virgo      (Aug 23 – Sep 22)
    10: 1,   # Libra      (Sep 23 – Oct 22)  — cycles back: 10→1
    11: 2,   # Scorpio    (Oct 23 – Nov 21)
    12: 3,   # Sagittarius(Nov 22 – Dec 21)
}


def _reduce_to_single(n: int) -> int:
    """Reduce integer to single digit 1-9 (numerological reduction)."""
    n = abs(n)
    while n > 9:
        n = sum(int(d) for d in str(n))
    return n if n > 0 else 9


def get_zodiac_sign(month: int) -> int:
    """Return zodiac sign number (1-12) for calendar month (1-12)."""
    return month


def get_nssfi_value(game_date: date) -> int:
    """
    Look up the NSSFI modifier value for a given date.

    Algorithm:
    1. Get the day-of-month position in the Lo Shu cycle (day % 9, mapped 1-9)
    2. Retrieve the Lo Shu natural square value for that position
    3. Apply the zodiac (month) multiplier from the outer ring
    4. Reduce back to single digit (1-9) for use in formula

    Args:
        game_date: Date of the game

    Returns:
        NSSFI integer modifier (1-9)
    """
    day = game_date.day
    month = game_date.month

    # Map day to Lo Shu position (1-9 cycle)
    lo_shu_pos = ((day - 1) % 9) + 1
    lo_shu_val = LO_SHU_BY_POSITION[lo_shu_pos]

    # Zodiac ring multiplier from outer ring
    zodiac_factor = ZODIAC_MULTIPLIERS.get(month, 1)

    # Combine and reduce
    raw = lo_shu_val * zodiac_factor
    return _reduce_to_single(raw)


def get_nssfi_extended(game_date: date) -> int:
    """
    Extended NSSFI value — includes the Date Digit Sum weighting.
    This matches the NSSFI instrument's inner concentric ring values
    which incorporate the full date position.

    Returns value typically in range 1-63 (before formula reduction).
    """
    day = game_date.day
    month = game_date.month
    year = game_date.year

    # Digit sum of the full date
    date_str = f"{month:02d}{day:02d}{year:04d}"
    digit_sum = sum(int(c) for c in date_str)

    # Lo Shu position
    lo_shu_pos = ((day - 1) % 9) + 1
    lo_shu_val = LO_SHU_BY_POSITION[lo_shu_pos]

    # Zodiac ring
    zodiac_factor = ZODIAC_MULTIPLIERS.get(month, 1)

    # Full NSSFI value = lo_shu × zodiac + digit_sum contribution
    raw = (lo_shu_val * zodiac_factor) + _reduce_to_single(digit_sum)
    return raw


def get_nssfi_grid_row(day: int) -> dict:
    """
    Return the full NSSFI row for a given day across all 12 months.
    Useful for displaying the instrument's center grid row.

    Returns dict: {month: nssfi_value} for months 1-12
    """
    from datetime import date as dt
    row = {}
    for month in range(1, 13):
        try:
            d = dt(2026, month, min(day, 28 if month == 2 else 30 if month in [4,6,9,11] else 31))
            row[month] = get_nssfi_value(d)
        except ValueError:
            row[month] = '-'
    return row


def describe_nssfi(game_date: date) -> str:
    """Human-readable NSSFI reading for a date."""
    val = get_nssfi_value(game_date)
    ext = get_nssfi_extended(game_date)
    lo_pos = ((game_date.day - 1) % 9) + 1
    lo_val = LO_SHU_BY_POSITION[lo_pos]
    zodiac = ZODIAC_MULTIPLIERS.get(game_date.month, 1)
    return (
        f"NSSFI Reading for {game_date.strftime('%m/%d/%Y')}:\n"
        f"  Day {game_date.day} → Lo Shu position {lo_pos} → value {lo_val}\n"
        f"  Month {game_date.month} → Zodiac ring factor {zodiac}\n"
        f"  Base NSSFI value: {val}\n"
        f"  Extended NSSFI value: {ext}"
    )
