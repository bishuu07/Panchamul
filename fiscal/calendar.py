"""
Nepal fiscal year calendar.

Nepal's fiscal year runs from 1 Shrawan to the last day of Ashadh (Bikram
Sambat), which lands in mid-July on the Gregorian calendar. The exact
Gregorian date of 1 Shrawan moves by a day between years, so it is looked
up from the table below (generated from the official BS calendar).

Fiscal year "2083/84" starts on 1 Shrawan 2083 and ends the day before
1 Shrawan 2084.
"""

from datetime import date, timedelta


# BS year -> Gregorian date of 1 Shrawan of that year.
SHRAWAN_1 = {
    2070: date(2013, 7, 16),
    2071: date(2014, 7, 17),
    2072: date(2015, 7, 17),
    2073: date(2016, 7, 16),
    2074: date(2017, 7, 16),
    2075: date(2018, 7, 17),
    2076: date(2019, 7, 17),
    2077: date(2020, 7, 16),
    2078: date(2021, 7, 16),
    2079: date(2022, 7, 17),
    2080: date(2023, 7, 17),
    2081: date(2024, 7, 16),
    2082: date(2025, 7, 17),
    2083: date(2026, 7, 17),
    2084: date(2027, 7, 17),
    2085: date(2028, 7, 16),
    2086: date(2029, 7, 16),
    2087: date(2030, 7, 17),
    2088: date(2031, 7, 17),
    2089: date(2032, 7, 16),
    2090: date(2033, 7, 16),
    2091: date(2034, 7, 17),
    2092: date(2035, 7, 17),
    2093: date(2036, 7, 16),
    2094: date(2037, 7, 17),
    2095: date(2038, 7, 17),
    2096: date(2039, 7, 17),
    2097: date(2040, 7, 16),
    2098: date(2041, 7, 17),
    2099: date(2042, 7, 17),
    2100: date(2043, 7, 17),
}

# BS year = AD year + 57 for dates on/after 1 Shrawan (mid-July).
BS_AD_OFFSET = 57


def shrawan_1(bs_year):
    """Gregorian date of 1 Shrawan for a BS year.

    Outside the table, falls back to 16 July (the earliest it ever lands);
    the dates of a fiscal year can be corrected on the Fiscal Years page.
    """

    if bs_year in SHRAWAN_1:
        return SHRAWAN_1[bs_year]

    return date(bs_year - BS_AD_OFFSET, 7, 16)


def fiscal_year_name(bs_year):
    """2083 -> '2083/84'."""

    return f'{bs_year}/{(bs_year + 1) % 100:02d}'


def fiscal_year_bounds(bs_year):
    """(start, end) Gregorian dates of the fiscal year starting in bs_year."""

    start = shrawan_1(bs_year)
    end = shrawan_1(bs_year + 1) - timedelta(days=1)

    return start, end


def bs_year_for(day):
    """BS year in which the fiscal year containing ``day`` starts."""

    bs_year = day.year + BS_AD_OFFSET

    if day < shrawan_1(bs_year):
        bs_year -= 1

    return bs_year
