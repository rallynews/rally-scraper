#!/usr/bin/env python3
"""
Signs of Progress — the three small line charts near the top of Bright Spots.

Every number comes straight from a public statistics source, fetched when the
issue is drafted, and every chart links to that source. Nothing here is written
by an AI: the one line under each chart is a template filled from the data.

How a chart earns its place (evaluate()):
  * a FIXED window per metric (since 2000, or the last 10 years, or the last 36
    months) — never a start date chosen to flatter the trend;
  * real improvement over that window, in the direction that is good for the
    metric, and a trend line pointing the same way;
  * recent data (at most 4 years old for yearly figures, 6 months for monthly);
  * nothing newer contradicting it: the latest figure is no worse than the ones
    just before it, and where a second source covers the same series, it agrees
    and has nothing newer that says otherwise.

Each issue gets three charts (pick()): at least one worldwide, three different
metrics, and no metric-and-place pair used in another issue within 28 days.
A handful of alternates ride along so an editor can swap one in Studio.

Sources (all free, no key): World Bank API, Our World in Data's chart CSVs,
Eurostat's dissemination API, and two cities' open-data portals (Socrata).
"""

import io
import re
import csv
import sys
import math
import random
import json
import hashlib
import datetime

import requests

UA = {"User-Agent": "RallyNews-BrightSpots/1.0 (+https://rally.news)"}

# ─────────────────────────────────────────────────────────────────────────────
# Places
# ─────────────────────────────────────────────────────────────────────────────
WORLD = "WLD"
# World Bank region aggregates.
WB_REGIONS = {
    "SSF": "Sub-Saharan Africa", "SAS": "South Asia", "EAS": "East Asia and the Pacific",
    "LCN": "Latin America and the Caribbean", "MEA": "the Middle East and North Africa",
    "ECS": "Europe and Central Asia", "NAC": "North America",
}
# Countries the charts may feature: ISO3 → name as it reads in a sentence.
COUNTRIES = {
    "USA": "the US", "CAN": "Canada", "MEX": "Mexico", "BRA": "Brazil", "ARG": "Argentina",
    "COL": "Colombia", "CHL": "Chile", "PER": "Peru", "GBR": "the UK", "FRA": "France",
    "DEU": "Germany", "ITA": "Italy", "ESP": "Spain", "POL": "Poland", "NLD": "the Netherlands",
    "SWE": "Sweden", "IRL": "Ireland", "PRT": "Portugal", "GRC": "Greece", "TUR": "Turkey",
    "EGY": "Egypt", "NGA": "Nigeria", "KEN": "Kenya", "ETH": "Ethiopia", "GHA": "Ghana",
    "ZAF": "South Africa", "RWA": "Rwanda", "TZA": "Tanzania", "SEN": "Senegal", "MAR": "Morocco",
    "IND": "India", "BGD": "Bangladesh", "PAK": "Pakistan", "CHN": "China", "JPN": "Japan",
    "KOR": "South Korea", "IDN": "Indonesia", "VNM": "Vietnam", "PHL": "the Philippines",
    "THA": "Thailand", "MYS": "Malaysia", "AUS": "Australia", "NZL": "New Zealand",
    "SAU": "Saudi Arabia", "UGA": "Uganda", "NPL": "Nepal", "KHM": "Cambodia",
}
# Eurostat geo codes for inflation.
EU_GEOS = {
    "EA": "the euro area", "EU": "the EU", "DE": "Germany", "FR": "France", "IT": "Italy",
    "ES": "Spain", "NL": "the Netherlands", "BE": "Belgium", "AT": "Austria", "PT": "Portugal",
    "IE": "Ireland", "PL": "Poland", "SE": "Sweden", "EL": "Greece", "FI": "Finland",
}
# Our World in Data's UCDP conflict regions.
UCDP_REGIONS = {
    "Africa (UCDP)": "Africa", "Americas (UCDP)": "the Americas",
    "Asia and Oceania (UCDP)": "Asia and Oceania", "Europe (UCDP)": "Europe",
    "Middle East (UCDP)": "the Middle East",
}

# ─────────────────────────────────────────────────────────────────────────────
# Fetchers: each returns {place_key: [(period, value), ...]}
# A period is an int year or a "YYYY-MM" string.
# ─────────────────────────────────────────────────────────────────────────────
def _get(url, params=None, timeout=90):
    last = None
    for _ in range(3):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as e:  # network blips are common; try again
            last = e
    raise last


def fetch_worldbank(indicator):
    r = _get(f"https://api.worldbank.org/v2/country/all/indicator/{indicator}",
             {"format": "json", "per_page": 20000, "date": "1990:2030"})
    rows = r.json()[1] or []
    out = {}
    for x in rows:
        code = x.get("countryiso3code") or (x.get("country") or {}).get("id")
        if x.get("value") is None or not code:
            continue
        out.setdefault(code, []).append((int(x["date"]), float(x["value"])))
    return out


def fetch_owid(slug, column, by="code"):
    """by="code" keys rows by ISO3 (OWID_WRL becomes WLD); by="entity" by name."""
    r = _get(f"https://ourworldindata.org/grapher/{slug}.csv", {"useColumnShortNames": "true"})
    out = {}
    for row in csv.DictReader(io.StringIO(r.text)):
        cols = column if isinstance(column, (list, tuple)) else [column]
        try:
            v = sum(float(row[c]) for c in cols)
        except (KeyError, ValueError, TypeError):
            continue
        key = row.get("code") if by == "code" else row.get("entity")
        if key == "OWID_WRL":
            key = WORLD
        if key:
            out.setdefault(key, []).append((int(row["year"]), v))
    return out


def fetch_eurostat_inflation():
    """Annual rate of change of the HICP, monthly, all items (ECOICOP ver. 2)."""
    r = _get("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/prc_hicp_minr",
             [("unit", "RCH_A"), ("coicop18", "TOTAL"), ("sinceTimePeriod", "2015-01")]
             + [("geo", g) for g in EU_GEOS])
    d = r.json()
    dims = d["id"]
    size = d["size"]
    idx = {k: d["dimension"][k]["category"]["index"] for k in dims}
    inv = {k: {v: c for c, v in idx[k].items()} for k in dims}
    out = {}
    for flat, value in d["value"].items():
        n, coords = int(flat), {}
        for k, s in zip(reversed(dims), reversed(size)):
            coords[k] = inv[k][n % s]
            n //= s
        out.setdefault(coords["geo"], []).append((coords["time"], float(value)))
    return out


# City homicides: complete calendar years only, counted from police incident data.
CITY_SOURCES = {
    "chicago": {
        "name": "Chicago", "domain": "data.cityofchicago.org", "dataset": "ijzp-q8t2",
        "query": "SELECT date_extract_y(date) AS y, count(*) AS n WHERE primary_type='HOMICIDE' GROUP BY y",
        "source": "City of Chicago open data", "page": "https://data.cityofchicago.org/d/ijzp-q8t2",
    },
    "nyc": {
        "name": "New York City", "domain": "data.cityofnewyork.us", "dataset": "qgea-i56i",
        "query": ("SELECT date_extract_y(cmplnt_fr_dt) AS y, count(*) AS n "
                  "WHERE ofns_desc='MURDER & NON-NEGL. MANSLAUGHTER' AND cmplnt_fr_dt>='2005-01-01' GROUP BY y"),
        "source": "NYC Open Data (NYPD)", "page": "https://data.cityofnewyork.us/d/qgea-i56i",
    },
}


def fetch_city(key):
    c = CITY_SOURCES[key]
    r = _get(f"https://{c['domain']}/resource/{c['dataset']}.json", {"$query": c["query"]})
    return {key: [(int(x["y"]), float(x["n"])) for x in r.json() if x.get("y")]}


# ─────────────────────────────────────────────────────────────────────────────
# Metrics
# ─────────────────────────────────────────────────────────────────────────────
# group: the reader-facing kind of chart; an issue never shows two of a group.
# window: ("since", year) or ("last", n periods). better: "down" | "up" | "toward2".
# min_change: the smallest improvement worth a chart, relative unless "abs".
def _wb_places():
    return {WORLD: "worldwide", **WB_REGIONS, **COUNTRIES}


METRICS = [
    {"id": "child_mortality", "group": "child_mortality", "better": "down", "window": ("since", 2000),
     "min_change": 0.10, "decimals": 0, "unit": " per 1,000 births",
     "fetch": lambda: fetch_worldbank("SH.DYN.MORT"), "places": _wb_places,
     "check": lambda: {k: [(y, v * 10) for y, v in s] for k, s in fetch_owid("child-mortality", "child_mortality_rate").items()},
     "check_source": "Our World in Data (UN IGME)",
     "fallback": {"fetch": lambda: {k: [(y, v * 10) for y, v in s] for k, s in fetch_owid("child-mortality", "child_mortality_rate").items()},
                  "source": "UN IGME, via Our World in Data",
                  "link": "https://ourworldindata.org/grapher/child-mortality?country={iso3}"},
     "source": "World Bank (UN IGME)",
     "link": "https://data.worldbank.org/indicator/SH.DYN.MORT?locations={wb2}",
     "line": "Child deaths {in_place}: down {pct}% since {y0}",
     "alt": "Deaths of children under five {in_place}, {y0} to {y1}: {a} down to {b} per 1,000 births"},
    {"id": "life_expectancy", "group": "life_expectancy", "better": "up", "window": ("since", 2000),
     "min_change": 0.03, "decimals": 1, "unit": " years",
     "fetch": lambda: fetch_worldbank("SP.DYN.LE00.IN"), "places": _wb_places,
     "check": lambda: fetch_owid("life-expectancy", "life_expectancy_0"),
     "check_source": "Our World in Data (UN WPP)",
     "fallback": {"fetch": lambda: fetch_owid("life-expectancy", "life_expectancy_0"),
                  "source": "UN WPP, via Our World in Data",
                  "link": "https://ourworldindata.org/grapher/life-expectancy?country={iso3}"},
     "source": "World Bank (UN WPP)",
     "link": "https://data.worldbank.org/indicator/SP.DYN.LE00.IN?locations={wb2}",
     "line": "Life expectancy {in_place}: {a} → {b} years",
     "alt": "Life expectancy {in_place}, {y0} to {y1}: {a} up to {b} years"},
    {"id": "electrification", "group": "electrification", "better": "up", "window": ("since", 2000),
     "min_change": ("abs", 5.0), "decimals": 0, "unit": "%", "max_start": 95,
     "fetch": lambda: fetch_worldbank("EG.ELC.ACCS.ZS"), "places": _wb_places,
     "fallback": {"fetch": lambda: fetch_owid("share-of-the-population-with-access-to-electricity", "eg_elc_accs_zs"),
                  "source": "World Bank, via Our World in Data",
                  "link": "https://ourworldindata.org/grapher/share-of-the-population-with-access-to-electricity?country={iso3}"},
     "source": "World Bank",
     "link": "https://data.worldbank.org/indicator/EG.ELC.ACCS.ZS?locations={wb2}",
     "line": "People with electricity {in_place}: {a}% → {b}%",
     "alt": "Share of people with electricity {in_place}, {y0} to {y1}: {a}% up to {b}%"},
    {"id": "hdi", "group": "hdi", "better": "up", "window": ("since", 2000),
     "min_change": 0.04, "decimals": 3, "unit": "",
     "fetch": lambda: fetch_owid("human-development-index", "hdi__sex_total"),
     "places": lambda: {WORLD: "worldwide", **COUNTRIES},
     "source": "UNDP, via Our World in Data",
     "link": "https://ourworldindata.org/grapher/human-development-index?country={iso3}",
     "line": "Human Development Index {in_place}: {a} → {b}",
     "alt": "Human Development Index {in_place}, {y0} to {y1}: {a} up to {b}"},
    {"id": "homicide_rate", "group": "crime", "better": "down", "window": ("last", 10),
     "min_change": 0.10, "decimals": 1, "unit": " per 100,000",
     "fetch": lambda: fetch_owid("homicide-rate-unodc",
                                 "value__category_total__sex_total__age_total__unit_of_measurement_rate_per_100_000_population"),
     "places": lambda: {WORLD: "worldwide", **COUNTRIES},
     "source": "UNODC, via Our World in Data",
     "link": "https://ourworldindata.org/grapher/homicide-rate-unodc?country={iso3}",
     "line": "Murder rate {in_place}: down {pct}% since {y0}",
     "alt": "Homicides per 100,000 people {in_place}, {y0} to {y1}: {a} down to {b}"},
    {"id": "city_homicides", "group": "crime", "better": "down", "window": ("last", 10),
     "min_change": 0.10, "decimals": 0, "unit": " homicides",
     "fetch": lambda: {k: v for c in CITY_SOURCES for k, v in fetch_city(c).items()},
     "places": lambda: {k: c["name"] for k, c in CITY_SOURCES.items()}, "scope": "city",
     "source": "{city_source}", "link": "{city_page}",
     "line": "Homicides in {place}: {a} → {b} a year",
     "alt": "Homicides recorded by police in {place} each year, {y0} to {y1}: {a} down to {b}"},
    {"id": "inflation", "group": "inflation", "better": "toward2", "window": ("last", 36),
     "min_change": 0.40, "decimals": 1, "unit": "%",
     "fetch": fetch_eurostat_inflation, "places": lambda: dict(EU_GEOS), "scope": "eurostat",
     "source": "Eurostat (HICP)",
     "link": "https://ec.europa.eu/eurostat/databrowser/view/prc_hicp_minr/default/table",
     "line": "Inflation in {place}: {a}% → {b}%",
     "alt": "Yearly inflation in {place}, {m0} to {m1}: {a}% down to {b}%"},
    {"id": "solar_prices", "group": "energy", "better": "down", "window": ("last", 10),
     "min_change": 0.20, "decimals": 2, "unit": " $/W",
     "fetch": lambda: fetch_owid("solar-pv-prices", "cost"),
     "places": lambda: {WORLD: "worldwide"},
     "source": "IRENA, via Our World in Data",
     "link": "https://ourworldindata.org/grapher/solar-pv-prices",
     "line": "Solar panel prices worldwide: down {pct}% since {y0}",
     "alt": "Price of solar panels worldwide, {y0} to {y1}: ${a} down to ${b} per watt"},
    {"id": "wind_cost", "group": "energy", "better": "down", "window": ("last", 10),
     "min_change": 0.20, "decimals": 3, "unit": " $/kWh",
     "fetch": lambda: fetch_owid("levelized-cost-of-energy", "onshore_wind"),
     "places": lambda: {WORLD: "worldwide"},
     "source": "IRENA, via Our World in Data",
     "link": "https://ourworldindata.org/grapher/levelized-cost-of-energy",
     "line": "Cost of wind power worldwide: down {pct}% since {y0}",
     "alt": "Cost of electricity from onshore wind worldwide, {y0} to {y1}: ${a} down to ${b} per kWh"},
    {"id": "conflicts", "group": "wars", "better": "down", "window": ("last", 10),
     "min_change": 0.15, "decimals": 0, "unit": " conflicts",
     "fetch": lambda: fetch_owid("number-of-armed-conflicts",
                                 ["number_ongoing_conflicts__conflict_type_intrastate",
                                  "number_ongoing_conflicts__conflict_type_interstate",
                                  "number_ongoing_conflicts__conflict_type_extrasystemic"], by="entity"),
     "places": lambda: {"World": "worldwide", **UCDP_REGIONS}, "scope": "ucdp",
     "source": "UCDP, via Our World in Data",
     "link": "https://ourworldindata.org/grapher/number-of-armed-conflicts",
     "line": "Wars between and within states {in_place}: {a} → {b}",
     "alt": "Armed conflicts involving states {in_place}, {y0} to {y1}: {a} down to {b}"},
    {"id": "conflict_deaths", "group": "wars", "better": "down", "window": ("last", 10),
     "min_change": 0.25, "decimals": 0, "unit": " deaths",
     "fetch": lambda: fetch_owid("deaths-in-armed-conflicts-by-region",
                                 "number_deaths_ongoing_conflicts__conflict_type_all", by="entity"),
     "places": lambda: {"World": "worldwide", **UCDP_REGIONS}, "scope": "ucdp",
     "source": "UCDP, via Our World in Data",
     "link": "https://ourworldindata.org/grapher/deaths-in-armed-conflicts-by-region",
     "line": "Deaths in wars {in_place}: down {pct}% since {y0}",
     "alt": "Deaths in armed conflicts {in_place}, {y0} to {y1}: {a} down to {b}"},
]

# ISO3 → ISO2 for World Bank links (the data pages take 2-letter codes).
WB_ISO2 = {
    "WLD": "1W", "SSF": "ZG", "SAS": "8S", "EAS": "Z4", "LCN": "ZJ", "MEA": "ZQ", "ECS": "Z7", "NAC": "XU",
    "USA": "US", "CAN": "CA", "MEX": "MX", "BRA": "BR", "ARG": "AR", "COL": "CO", "CHL": "CL", "PER": "PE",
    "GBR": "GB", "FRA": "FR", "DEU": "DE", "ITA": "IT", "ESP": "ES", "POL": "PL", "NLD": "NL", "SWE": "SE",
    "IRL": "IE", "PRT": "PT", "GRC": "GR", "TUR": "TR", "EGY": "EG", "NGA": "NG", "KEN": "KE", "ETH": "ET",
    "GHA": "GH", "ZAF": "ZA", "RWA": "RW", "TZA": "TZ", "SEN": "SN", "MAR": "MA", "IND": "IN", "BGD": "BD",
    "PAK": "PK", "CHN": "CN", "JPN": "JP", "KOR": "KR", "IDN": "ID", "VNM": "VN", "PHL": "PH", "THA": "TH",
    "MYS": "MY", "AUS": "AU", "NZL": "NZ", "SAU": "SA", "UGA": "UG", "NPL": "NP", "KHM": "KH",
}


# ─────────────────────────────────────────────────────────────────────────────
# Evaluation
# ─────────────────────────────────────────────────────────────────────────────
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _months(p):
    y, m = p.split("-")
    return int(y) * 12 + int(m) - 1


def _label(p):
    if isinstance(p, int):
        return str(p)
    y, m = p.split("-")
    return f"{MONTHS[int(m) - 1]} {y}"


def _slope(values):
    n = len(values)
    if n < 2:
        return 0.0
    mx = (n - 1) / 2
    my = sum(values) / n
    den = sum((i - mx) ** 2 for i in range(n))
    return sum((i - mx) * (v - my) for i, v in enumerate(values)) / den


def _goodness(v, better):
    """A number where bigger is better, whatever the metric."""
    if better == "down":
        return -v
    if better == "toward2":
        return -abs(v - 2.0)
    return v


def evaluate(series, spec, today):
    """The window of `series` to chart, or None with the reason it fails.

    Returns (window_points, None) or (None, reason)."""
    monthly = spec["better"] == "toward2"
    pts = sorted(series, key=lambda p: _months(p[0]) if monthly else p[0])
    # Complete periods only: the current year (or month) is still being counted.
    if monthly:
        now_m = today.year * 12 + today.month - 1
        pts = [p for p in pts if _months(p[0]) < now_m]
    else:
        pts = [p for p in pts if p[0] < today.year]
    if len(pts) < 4:
        return None, "too little data"
    latest = pts[-1][0]
    # Recency.
    if monthly:
        if (today.year * 12 + today.month - 1) - _months(latest) > 6:
            return None, "latest data older than 6 months"
    elif today.year - latest > 4:
        return None, "latest data older than 4 years"
    # The fixed window.
    kind, n = spec["window"]
    if monthly:
        start_m = _months(latest) - n
        win = [p for p in pts if _months(p[0]) >= start_m]
        if not win or _months(win[0][0]) > start_m + 2:
            return None, "no data at the start of the window"
    else:
        start_y = n if kind == "since" else latest - n
        win = [p for p in pts if p[0] >= start_y]
        if not win or win[0][0] > start_y + 2:
            return None, "no data at the start of the window"
    if len(win) < 4:
        return None, "too few points in the window"
    a, b = win[0][1], win[-1][1]
    better = spec["better"]
    if spec.get("max_start") is not None and a > spec["max_start"]:
        return None, "already near the ceiling"
    # Real improvement over the window.
    mc = spec["min_change"]
    if better == "toward2":
        # Back near the 2% target (0–3%), from clearly further away.
        if not (abs(b - 2) <= abs(a - 2) * (1 - mc) and 0 <= b <= 3.0):
            return None, "not clearly back toward 2%"
    elif isinstance(mc, tuple):
        gain = (b - a) if better == "up" else (a - b)
        if gain < mc[1]:
            return None, "change too small"
    else:
        if a == 0:
            return None, "zero at the start"
        rel = (b - a) / abs(a)
        if (better == "up" and rel < mc) or (better == "down" and -rel < mc):
            return None, "change too small"
    # A trend, not just two endpoints.
    if _slope([_goodness(v, better) for _, v in win]) <= 0:
        return None, "the trend line points the wrong way"
    # Nothing newer contradicts it: the latest is no worse than the two (yearly)
    # or three (monthly) figures before it, give or take rounding.
    look = 3 if monthly else 2
    tol = 0.3 if monthly else 0.02 * max(abs(b), 1e-9)
    for _, v in win[-1 - look:-1]:
        if _goodness(b, better) < _goodness(v, better) - tol:
            return None, "the latest figure turned back"
    return win, None


def contradicted(win, other, spec):
    """A second source covering the same series disagrees with it, or has a
    newer figure that undoes the improvement. Returns a reason or None."""
    if not other:
        return None
    other = dict(other)
    last_p, last_v = win[-1]
    if last_p in other and abs(other[last_p] - last_v) > 0.05 * max(abs(last_v), 1e-9):
        return f"second source disagrees ({other[last_p]:.4g} vs {last_v:.4g})"
    for p, v in other.items():
        if p > last_p and _goodness(v, spec["better"]) < _goodness(last_v, spec["better"]) - 0.02 * abs(last_v):
            return f"second source's newer figure for {p} is worse"
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Candidates
# ─────────────────────────────────────────────────────────────────────────────
def _fmt(v, decimals):
    s = f"{v:,.{decimals}f}"
    return s


def allowed_numbers(points):
    """Every number a line about a chart of these points may contain: its first
    and last values (at 0–3 decimals, with or without thousands commas), their
    periods' years, the span in years, and the change between them in percent.
    api/brightspots.php has the same rule for edits made in Studio."""
    vals = set()
    (p0, a), (p1, b) = points[0], points[-1]
    for v in (a, b):
        for d in range(0, 4):
            vals.add(f"{v:.{d}f}")
            vals.add(f"{v:,.{d}f}")
    y0, y1 = _year(p0), _year(p1)
    for y in (y0, y1):
        if y:
            vals.add(str(y))
    if y0 and y1:
        vals.add(str(y1 - y0))
    if a:
        pct = abs(b - a) / abs(a) * 100
        vals.update({f"{pct:.0f}", f"{pct:.1f}"})
        if b and abs(a / b) >= 1.5:
            vals.add(f"{abs(a / b):.0f}")      # "halved" is fine; "3 times lower" too
        if a and abs(b / a) >= 1.5:
            vals.add(f"{abs(b / a):.0f}")
    for v in list(vals):
        if "." in v:
            vals.add(v.rstrip("0").rstrip("."))
    return sorted(vals)


def _year(p):
    m = re.search(r"(1[89]|20)\d\d", str(p))
    return int(m.group()) if m else None


def _scope(spec, key):
    if key in (WORLD, "World"):
        return "world"
    if spec.get("scope") == "city":
        return "city"
    if key in WB_REGIONS or key in UCDP_REGIONS or key in ("EA", "EU"):
        return "region"
    return "country"


def build_candidate(spec, key, name, win, today, cross=None):
    a, b = win[0][1], win[-1][1]
    d = spec["decimals"]
    pct = round(abs(b - a) / abs(a) * 100) if a else None
    world = _scope(spec, key) == "world"
    in_place = "worldwide" if world else f"in {name}"
    place = "the world" if world else name
    city = CITY_SOURCES.get(key, {})
    fmt = {
        "in_place": in_place, "place": place, "pct": pct,
        "a": _fmt(a, d), "b": _fmt(b, d),
        "y0": str(win[0][0])[:4], "y1": str(win[-1][0])[:4],
        "m0": _label(win[0][0]), "m1": _label(win[-1][0]),
        "wb2": WB_ISO2.get(key, key), "iso3": key,
        "city_source": city.get("source", ""), "city_page": city.get("page", ""),
    }
    line = spec["line"].format(**fmt)
    line = line[0].upper() + line[1:]
    return {
        "id": f"{spec['id']}:{key}",
        "metric": spec["id"], "group": spec["group"], "place_key": key, "place": place,
        "scope": _scope(spec, key), "world": world,
        "line": line,
        "alt": spec["alt"].format(**fmt),
        "source": spec["source"].format(**fmt),
        "url": spec["link"].format(**fmt),
        "asof": _label(win[-1][0]),
        "points": [[_label(p), round(v, 4)] for p, v in win],
        "better": spec["better"],
        "numbers": allowed_numbers(win),
        "cross_checked": bool(cross),
        "fetched_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    }


def candidates(today=None, log=print):
    """Every chart that passes the tests today, across all metrics."""
    today = today or datetime.date.today()
    out = []
    for spec in METRICS:
        other = None
        try:
            data = spec["fetch"]()
            if spec.get("check"):
                try:
                    other = spec["check"]()
                except Exception as e:
                    log(f"[warn] progress: {spec['id']} cross-check source failed: {e}")
        except Exception as e:
            fb = spec.get("fallback")
            if not fb:
                log(f"[warn] progress: {spec['id']} fetch failed: {e}")
                continue
            log(f"[warn] progress: {spec['id']} main source failed ({e}); using {fb['source']}")
            try:
                data = fb["fetch"]()
            except Exception as e2:
                log(f"[warn] progress: {spec['id']} fallback failed too: {e2}")
                continue
            spec = {**spec, "source": fb["source"], "link": fb["link"]}
        passed = 0
        for key, name in spec["places"]().items():
            series = data.get(key)
            if not series:
                continue
            win, why = evaluate(series, spec, today)
            if not win:
                continue
            o = (other or {}).get(key)
            bad = contradicted(win, o, spec) if o else None
            if bad:
                log(f"progress: {spec['id']}:{key} dropped — {bad}")
                continue
            out.append(build_candidate(spec, key, name, win, today, cross=bool(o)))
            passed += 1
        log(f"progress: {spec['id']}: {passed} place(s) pass")
    return out


def pick(cands, issue_date, used_keys=(), k=3, alternates=9):
    """(three charts, alternates) for an issue.

    At least one worldwide; three different groups; nothing whose id is in
    used_keys (charts in other issues within 28 days); varied scopes. Seeded by
    the issue date so a re-draft of the same issue is stable."""
    rng = random.Random(f"progress-{issue_date}")
    used = set(used_keys)
    pool = [c for c in cands if c["id"] not in used]
    rng.shuffle(pool)
    world = [c for c in pool if c["world"]]
    if not world:
        return [], []
    # One worldwide chart, then one chart from each of two other kinds, each
    # kind equally likely however many places it has (HDI passes nearly
    # everywhere; it shouldn't win most weeks for that). Prefer a scope
    # (country / region / city) not yet shown.
    chosen = [world[0]]
    by_group = {}
    for c in pool:
        by_group.setdefault(c["group"], []).append(c)
    groups = [g for g in by_group if g != chosen[0]["group"]]
    rng.shuffle(groups)
    for g in groups:
        if len(chosen) == k:
            break
        opts = sorted(by_group[g], key=lambda c: (c["world"], c["scope"] in {x["scope"] for x in chosen}))
        chosen.append(opts[0])
    alts, groups = [], {}
    for c in pool:
        if c in chosen or len(alts) >= alternates:
            continue
        if groups.get(c["group"], 0) >= 2:
            continue
        groups[c["group"]] = groups.get(c["group"], 0) + 1
        alts.append(c)
    if not any(c["world"] for c in alts):
        extra = next((c for c in world if c not in chosen and c not in alts), None)
        if extra:
            alts.append(extra)
    return chosen, alts


# ─────────────────────────────────────────────────────────────────────────────
# Checking again before the send
# ─────────────────────────────────────────────────────────────────────────────
def _metric(mid):
    return next((m for m in METRICS if m["id"] == mid), None)


def recheck(items, alternates, today=None, log=print):
    """Re-verify the drafted charts against the sources as they are now.

    An issue can be drafted weeks ahead; if a source has since published a
    figure that undoes a chart's trend, that chart is swapped for an alternate
    that still passes (keeping one worldwide chart and three different kinds),
    or left out. Charts made in Studio are the editor's, and are kept. If a
    source can't be reached the chart is kept as drafted."""
    today = today or datetime.date.today()
    cache = {}

    def still_ok(c):
        spec = _metric(c.get("metric"))
        if not spec:
            return True     # a chart made in Studio
        if c["metric"] not in cache:
            fell_back = False
            try:
                data = spec["fetch"]()
            except Exception:
                fell_back = True
                try:
                    data = spec["fallback"]["fetch"]() if spec.get("fallback") else None
                except Exception:
                    data = None
            cache[c["metric"]] = (data, fell_back)
        data, fell_back = cache[c["metric"]]
        if data is None:
            return True     # can't tell; keep it
        series = data.get(c["place_key"])
        if not series:
            # The stand-in source doesn't cover every place the main one does
            # (World Bank regions): that's "can't tell", not a failed check.
            return fell_back
        win, why = evaluate(series, spec, today)
        if not win:
            log(f"progress: {c['id']} no longer passes ({why})")
            return False
        return True

    kept = [c for c in items if still_ok(c)]
    spare = [c for c in alternates or [] if c not in kept]
    while len(kept) < len(items) and spare:
        need_world = not any(c.get("world") for c in kept)
        groups = {c.get("group") for c in kept}
        nxt = next((c for c in spare if (c.get("world") or not need_world) and c.get("group") not in groups), None)
        if not nxt:
            break
        spare.remove(nxt)
        if still_ok(nxt):
            log(f"progress: swapped in {nxt['id']}")
            kept.append(nxt)
    return kept


def custom_item(ed):
    """A chart an editor made in Studio, or None if it isn't complete.

    Needs a line, a source name, an http(s) link to the source, and 2–60
    points [label, number]. Not marked differently from a drafted chart."""
    if not isinstance(ed, dict):
        return None
    line = re.sub(r"\s+", " ", str(ed.get("line") or "")).strip()[:160]
    source = re.sub(r"\s+", " ", str(ed.get("source") or "")).strip()[:120]
    url = str(ed.get("url") or "").strip()
    if not line or not source or not re.match(r"(?i)^https?://\S+$", url) or len(url) > 1000:
        return None
    pts = []
    for p in ed.get("points") or []:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            continue
        try:
            v = float(p[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(v):
            pts.append([re.sub(r"\s+", " ", str(p[0])).strip()[:12], v])
    if not 2 <= len(pts) <= 60:
        return None
    key = hashlib.sha256(json.dumps([line, source, url, pts]).encode()).hexdigest()[:12]
    return {
        "id": f"custom:{key}", "metric": "custom", "group": f"custom:{key}",
        "place_key": "", "place": "", "scope": "world" if ed.get("world") else "custom",
        "world": bool(ed.get("world")), "line": line, "alt": line, "source": source, "url": url,
        "asof": pts[-1][0], "points": pts, "better": "", "numbers": allowed_numbers(pts),
        "custom": True,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Numbers in an edited line (Python twin of the check in api/brightspots.php)
# ─────────────────────────────────────────────────────────────────────────────
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def unverified_numbers(line, cand):
    allowed = set(cand.get("numbers") or [])
    bad = []
    for n in NUM_RE.findall(line or ""):
        n = n.rstrip(",").rstrip(".")
        if n not in allowed and n.replace(",", "") not in allowed:
            bad.append(n)
    return bad


# ─────────────────────────────────────────────────────────────────────────────
# The chart image
# ─────────────────────────────────────────────────────────────────────────────
CHART_W, CHART_H = 176, 64          # CSS pixels in the email
CHART_SCALE = 3                     # drawn at 3x for sharp phones
CHART_COLOR = (90, 119, 94, 255)    # Rally green #5A775E


def chart_png(values):
    """A minimalist line chart: the line and a dot on the latest value, on a
    transparent background, as PNG bytes. Drawn 4x larger again and scaled down
    for smooth edges."""
    from PIL import Image, ImageDraw
    ss = 4
    W, H = CHART_W * CHART_SCALE, CHART_H * CHART_SCALE
    big = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    # As in the approved design: the line spans the width, 4px clear top and
    # bottom, 2px stroke, a 3.5px dot on the latest value, nothing else.
    pad_x, pad_y = 4 * CHART_SCALE * ss, 4 * CHART_SCALE * ss
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    n = len(values)
    pts = [(pad_x + i / max(n - 1, 1) * (W * ss - 2 * pad_x),
            pad_y + (hi - v) / span * (H * ss - 2 * pad_y)) for i, v in enumerate(values)]
    width = 2 * CHART_SCALE * ss
    d.line(pts, fill=CHART_COLOR, width=width, joint="curve")
    r = width / 2
    for x, y in pts[:1]:  # round the line's start cap
        d.ellipse([x - r, y - r, x + r, y + r], fill=CHART_COLOR)
    x, y = pts[-1]
    r = 3.5 * CHART_SCALE * ss
    d.ellipse([x - r, y - r, x + r, y + r], fill=CHART_COLOR)
    img = big.resize((W, H), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def chart_id(png):
    return hashlib.sha256(png).hexdigest()


if __name__ == "__main__":
    # python progress.py — print today's passing candidates and a sample pick.
    cs = candidates()
    for c in cs:
        print(f"{c['id']:<32} {c['line']}  [{c['asof']}]{' ✓cross' if c['cross_checked'] else ''}")
    chosen, alts = pick(cs, datetime.date.today().isoformat())
    print("\nPick:", [c["id"] for c in chosen], "\nAlternates:", [c["id"] for c in alts])
