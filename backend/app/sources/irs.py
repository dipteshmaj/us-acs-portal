"""
IRS Statistics of Income (SOI) Individual Income Tax ZIP Code Data.

Amounts are in thousands of dollars in every format read here. Averages are
per return that reports the item (as city-data.com shows them), e.g.
avg_taxable_interest = taxable interest / returns with taxable interest.
State totals come from ZIP 00000 rows (CSV) or the "Total" row (2004
spreadsheets); ZIP 99999 aggregates suppressed small ZIPs and is skipped.
"""

import csv
import io
import zipfile

from . import fetch
from .catalog import IRS_METRICS, USPS_TO_FIPS, STATE_FIPS

CSV_URL = "https://www.irs.gov/pub/irs-soi/{yy}zpallnoagi.csv"
ZIP_URL = "https://www.irs.gov/pub/irs-soi/{year}zipcode.zip"
FIRST_CSV_YEAR = 2011      # {yy}zpallnoagi.csv published on its own
ZIPPED_CSV_YEARS = (2009, 2010)   # same CSV, inside {year}zipcode.zip
XLS_YEARS = (2004,)        # one .xls per state inside {year}zipcode.zip
# One row per ZIP and AGI size class, inside {year}zipcode.zip: member name
# suffix and dollars per amount unit. No state totals; 2008 also lacks the
# per-item return counts, so only returns and avg_agi are available.
CLASS_CSV_YEARS = {
    2005: ("zipcode05.csv", 1000), 2006: ("zipcode06.csv", 1000),
    2007: ("zipcode07.csv", 1), 2008: ("08zpall.csv", 1),
}

METRICS = list(IRS_METRICS)
ZIP_COLUMNS = (
    [("zip_code", "TEXT"), ("state_fips", "TEXT")]
    + [(m, "NUMERIC") for m in METRICS]
)
STATE_COLUMNS = (
    [("state_fips", "TEXT"), ("state", "TEXT")]
    + [(f"{m}_state", "NUMERIC") for m in METRICS]
)
# Totals needed, in this order: returns, AGI, then (returns, amount) pairs
# for wages, taxable interest and ordinary dividends.
FIELDS = ["N1", "A00100", "N00200", "A00200", "N00300", "A00300",
          "N00600", "A00600"]


def url_for(year: int) -> str:
    """Download URL for a tax year."""
    if year >= FIRST_CSV_YEAR:
        return CSV_URL.format(yy=f"{year % 100:02d}")
    return ZIP_URL.format(year=year)


def candidate_years(now_year: int) -> list:
    """Tax years that may be published (the newest lags ~2 years)."""
    return sorted(list(XLS_YEARS) + list(CLASS_CSV_YEARS)
                  + list(ZIPPED_CSV_YEARS)
                  + list(range(FIRST_CSV_YEAR, now_year)))


def metrics(totals) -> list:
    """Totals in FIELDS order -> values in METRICS order."""
    n1, agi, n_wage, wage, n_int, interest, n_div, div = totals

    def avg(amount, n):
        if amount is None or not n:
            return None
        return round(amount * 1000 / n)

    def pct(n, total):
        if n is None or not total:
            return None
        return round(100 * n / total, 1)

    return [
        int(n1) if n1 is not None else None, avg(agi, n1),
        avg(wage, n_wage), pct(n_wage, n1),
        avg(interest, n_int), pct(n_int, n1),
        avg(div, n_div), pct(n_div, n1),
    ]


def _float(text):
    text = str(text).strip().replace(",", "")
    try:
        return float(text) if text else None
    except ValueError:
        return None    # suppressed ("*") or footnote markers


def parse_csv(text: str):
    """zpallnoagi CSV -> (zip_rows, state_rows)."""
    reader = csv.reader(io.StringIO(text))
    header = [h.strip().upper() for h in next(reader)]
    idx = {name: header.index(name) for name in FIELDS if name in header}
    i_zip, i_fips = header.index("ZIPCODE"), header.index("STATEFIPS")
    i_stub = header.index("AGI_STUB") if "AGI_STUB" in header else None
    zips, states = [], []
    for row in reader:
        if not row or (i_stub is not None and row[i_stub].strip() != "0"):
            continue
        zip_code = row[i_zip].strip().zfill(5)
        fips = row[i_fips].strip().zfill(2)
        totals = [_float(row[idx[f]]) if f in idx else None for f in FIELDS]
        if zip_code == "00000":
            states.append([fips, STATE_FIPS.get(fips)] + metrics(totals))
        elif zip_code != "99999":
            zips.append([zip_code, fips] + metrics(totals))
    return zips, states


def parse_class_csv(text: str, unit: int) -> list:
    """
    CSV with one row per ZIP and AGI size class (2005-2008): sums the
    classes per ZIP. `unit` is dollars per amount (1000 or 1). Rows whose
    class isn't 1-7 (a few malformed 2006 rows) are skipped.
    """
    reader = csv.reader(io.StringIO(text))
    header = [h.strip().upper() for h in next(reader)]
    idx = {name: header.index(name) for name in FIELDS if name in header}
    i_zip, i_state = header.index("ZIPCODE"), header.index("STATE")
    i_class = header.index("AGI_CLASS")
    sums, states = {}, {}
    classes = {str(c) for c in range(1, 8)}
    for row in reader:
        if len(row) < len(header) or row[i_class].strip() not in classes:
            continue
        zip_code = row[i_zip].strip().zfill(5)
        if zip_code in ("00000", "99999"):
            continue
        totals = sums.setdefault(zip_code, [0.0] * len(FIELDS))
        for k, name in enumerate(FIELDS):
            value = _float(row[idx[name]]) if name in idx else None
            if value is None or totals[k] is None:
                totals[k] = None
            else:
                totals[k] += value * unit / 1000 if name[0] == "A" else value
        states[zip_code] = USPS_TO_FIPS.get(row[i_state].strip().upper())
    return [[z, states[z]] + metrics(t) for z, t in sums.items()]


def parse_xls_rows(rows: list, usps: str):
    """
    Rows of one 2004 state spreadsheet -> (zip_rows, state_row). Columns are
    found from the header row ("Number of returns", "Adjusted Gross Income",
    and (returns, amount) groups for wages, interest and dividends).
    """
    head = next(i for i, r in enumerate(rows)
                if any(str(c).strip() == "Number of returns" for c in r))
    groups = {str(c).strip().lower(): i for i, c in enumerate(rows[head])}
    pairs = [groups[g] for g in ("salaries and wages", "taxable interest",
                                 "taxable dividends")]
    cols = [groups["number of returns"], groups["adjusted gross income"]]
    for start in pairs:
        cols += [start, start + 1]
    fips = USPS_TO_FIPS.get(usps)
    zips, state = [], None
    for r in rows[head + 1:]:
        first = str(r[0]).strip()
        try:
            zip_code = f"{int(float(first)):05d}"
        except ValueError:
            # State totals: the first non-ZIP row with a positive return
            # count (labelled "Total", the state name, or nothing). The
            # column-number row (-1, -2, ...) and size-class rows are skipped.
            returns = _float(r[cols[0]])
            if state is None and returns is not None and returns > 0:
                state = [fips, usps] + metrics([_float(r[c]) for c in cols])
            continue
        if zip_code not in ("00000", "99999"):
            zips.append([zip_code, fips]
                        + metrics([_float(r[c]) for c in cols]))
    return zips, state


def parse_xls_zip(data: bytes):
    """{year}zipcode.zip with one .xls per state -> (zip_rows, state_rows)."""
    import xlrd  # pylint: disable=import-outside-toplevel
    zips, states = [], []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in sorted(z.namelist()):
            if not name.lower().endswith(".xls"):
                continue
            usps = name.rsplit(".", 1)[0][-2:].upper()
            book = xlrd.open_workbook(file_contents=z.read(name))
            sheet = book.sheet_by_index(0)
            rows = [sheet.row_values(i) for i in range(sheet.nrows)]
            z_rows, s_row = parse_xls_rows(rows, usps)
            zips += z_rows
            if s_row:
                states.append(s_row)
    return zips, states


def build(year: int):
    """Download and parse one tax year -> (zip_rows, state_rows, url)."""
    url = url_for(year)
    if year >= FIRST_CSV_YEAR:
        text = fetch.get_bytes(url).decode("latin-1")
        zips, states = parse_csv(text)
    elif year in ZIPPED_CSV_YEARS or year in CLASS_CSV_YEARS:
        suffix = CLASS_CSV_YEARS.get(year, ("zpallnoagi.csv",))[0]
        with zipfile.ZipFile(io.BytesIO(fetch.get_bytes(url))) as z:
            name = next(n for n in z.namelist()
                        if n.lower().endswith(suffix))
            text = z.read(name).decode("latin-1")
        if year in CLASS_CSV_YEARS:
            zips, states = parse_class_csv(text, CLASS_CSV_YEARS[year][1]), []
        else:
            zips, states = parse_csv(text)
    else:
        zips, states = parse_xls_zip(fetch.get_bytes(url))
    zips.sort()
    states.sort(key=lambda r: r[0] or "")
    return zips, states, url
