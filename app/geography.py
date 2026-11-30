"""Data-driven global geography for Raven.

All country knowledge lives in structured metadata (geography_world.py),
generation logic remains reusable and free of if/else per country.

- 193 countries with ISO 3166-1 codes, UN M49 regions, currency, languages,
  payments, transport, etc.; settlements come from GeoNames.
- Geography creates context (language, currency, payment, transport, housing,
  food, media, digital, urban) not personality.
"""

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Tuple
from . import economy
from .geography_world import COUNTRIES_WORLD
from .reference_data import reference_prior
from .utils import choose

_PLACES_FILE = Path(__file__).resolve().parent.parent / "data" / "reference" / "places.json"


@lru_cache(maxsize=1)
def _places() -> dict:
    """GeoNames settlements: {alpha2: {"U"|"R": [[admin, name, population], ...]}}."""
    return json.loads(_PLACES_FILE.read_text(encoding="utf-8"))


def _registry() -> dict:
    """Hand-kept registry attributes joined with sourced reference data."""
    labels = economy.assumptions()["isic_labels"]
    out = {}
    for name, item in COUNTRIES_WORLD.items():
        ref = economy.country(item["code"])
        m49 = ref["m49"]
        subregion = m49["intermediate"] or m49["subregion"]
        found = _places()[item["code"]]
        out[name] = {
            **item,
            "subregion": subregion, "m49": m49["m49"], "m49_region": m49["region"], "m49_subregion": m49["subregion"],
            "income": economy.median_annual_wage(item["code"]),
            "population": ref["population"], "urban_share": ref["urban"],
            "industries": tuple(labels.values()),
            "places": tuple((p[0], p[1], subregion) for p in found["U"] + found["R"]),
        }
    return out


COUNTRIES = _registry()

# Coverage tiers are intentionally NOT exposed: every supported country is a
# first-class product citizen. Per-country registry values (places, languages,
# income scales, selection weights) exist internally where justified, but no
# visible core/fallback/deep/standard distinction is presented to frontend
# users. The only documented geographic limitation is that city-language
# affinity tuning currently covers a small set of known metros; everywhere
# else a generic dominant-language weighting applies.

@dataclass(frozen=True)
class GeographicContext:
    country: str
    country_code: str  # alpha-2
    alpha3: str
    numeric: str
    continent: str
    subregion: str
    state: str
    city: str
    region: str  # macro region / subregion label for cultural_context
    nationality: str
    languages: Tuple[str, ...]
    currency: str
    income_scale: int
    industries: Tuple[str, ...]
    platforms: Tuple[str, ...]
    payments: Tuple[str, ...]
    transport: Tuple[str, ...]
    foods: Tuple[str, ...]
    religions: Tuple[str, ...]
    urban_rural: str
    digital_access: float
    cost_factor: float
    housing_types: Tuple[str, ...]
    shopping_ecosystems: Tuple[str, ...]
    city_tier: str
    climate: str
    urban_share: float

def supported_countries() -> Tuple[str, ...]:
    return tuple(sorted(COUNTRIES.keys()))

def supported_languages() -> set[str]:
    return {lang for item in COUNTRIES.values() for lang in item["languages"]}

def supported_currencies() -> set[str]:
    return {item["currency"] for item in COUNTRIES.values()}

def supported_continents() -> Tuple[str, ...]:
    return tuple(sorted({item["continent"] for item in COUNTRIES.values()}))

def supported_subregions() -> Tuple[str, ...]:
    return tuple(sorted({item["subregion"] for item in COUNTRIES.values()}))

def _fallback_item(country: str) -> dict:
    # Direct hit
    if country in COUNTRIES:
        return COUNTRIES[country]
    # Fallback by subregion/region not needed as we have all countries, but keep for robustness
    # Search by code
    for v in COUNTRIES.values():
        if v["code"] == country or v["alpha3"] == country:
            return v
    raise ValueError(f"Unsupported country: {country}")

def resolve_country_name(value: str) -> str:
    """Canonical country name for a name, alpha-2 or alpha-3 code (case-insensitive).

    Single shared helper for generation, filtering, analytics and validation
    so country lists are never duplicated across files.
    """
    if not isinstance(value, str):
        raise ValueError(f"Unsupported country: {value!r}")
    text = value.strip()
    if text in COUNTRIES:
        return text
    lowered = text.lower()
    for name, item in COUNTRIES.items():
        if (name.lower() == lowered or item["code"].lower() == lowered
                or item["alpha3"].lower() == lowered):
            return name
    raise ValueError(f"Unsupported country: {value!r}")


def resolve_country_code(value: str) -> str:
    """Return the ISO 3166-1 alpha-2 code for a country name, alpha-2 or
    alpha-3 code (case-insensitive). Used to look up country metadata from a
    profile's country name or code."""
    name = resolve_country_name(value)
    return COUNTRIES[name]["code"]

def country_summary(country: str) -> dict:
    """Frontend-ready registry record for one country (dropdowns, analytics)."""
    name = resolve_country_name(country)
    item = COUNTRIES[name]
    return {
        "name": name,
        "alpha2": item["code"],
        "alpha3": item["alpha3"],
        "numeric": item["numeric"],
        "continent": item["continent"],
        "subregion": item["subregion"],
        "nationality": item["nationality"],
        "currency": item["currency"],
        "m49": item["m49"],
        "m49_region": item["m49_region"],
        "m49_subregion": item["m49_subregion"],
        "languages": list(item["languages"]),
    }

def country_registry() -> list[dict]:
    """Full canonical registry (sorted by name) for dropdowns and validation."""
    return [country_summary(name) for name in sorted(COUNTRIES.keys())]

def get_context(rng, country_mode: str = "global", country: str | None = None, region: str | None = None, continent: str | None = None, countries: list[str] | None = None, country_sampling: str = "balanced") -> GeographicContext:
    def weight(names):
        """Equal country weights, or weights proportional to population."""
        return [COUNTRIES[n]["population"] if country_sampling == "population" else 1 for n in names]

    # Resolve country
    chosen = country
    if country_mode == "multiple":
        if not countries:
            raise ValueError("countries must be a non-empty list for multiple-country generation")
        canonical = []
        for entry in countries:
            name = resolve_country_name(entry)
            if name not in canonical:
                canonical.append(name)
        weights = weight(canonical)
        chosen = choose(rng, canonical, weights)
    elif country_mode == "global" or country_mode == "random":
        # weighted random across all countries
        names = list(COUNTRIES.keys())
        weights = weight(names)
        chosen = choose(rng, names, weights)
    elif country_mode == "continent":
        # continent param can be in region or continent arg
        target_cont = continent or region or country
        candidates = [n for n, v in COUNTRIES.items() if v["continent"].lower() == target_cont.lower()]
        if not candidates:
            # try subregion
            candidates = [n for n, v in COUNTRIES.items() if v["subregion"].lower() == target_cont.lower()]
        if not candidates:
            raise ValueError(f"Unsupported continent/region: {target_cont}")
        weights = weight(candidates)
        chosen = choose(rng, candidates, weights)
    elif country_mode == "region" or country_mode == "subregion":
        target_reg = region or country
        candidates = [n for n, v in COUNTRIES.items() if v["subregion"].lower() == target_reg.lower() or v["continent"].lower() == target_reg.lower()]
        if not candidates:
            raise ValueError(f"Unsupported region: {target_reg}")
        weights = weight(candidates)
        chosen = choose(rng, candidates, weights)
    else:  # specific
        chosen = resolve_country_name(chosen)

    item = _fallback_item(chosen)
    # Urban/rural follows the country's urban share (World Bank / UN); the place
    # is then drawn from GeoNames settlements of that kind, cities by population.
    found = _places()[item["code"]]
    urban_share = item["urban_share"]
    pools = {kind: found[kind] for kind in ("U", "R")}
    if region and country_mode == "specific":
        matched = {k: [p for p in v if p[0].lower() == region.lower()] for k, v in pools.items()}
        if any(matched.values()):
            pools = matched
    urban = rng.random() < urban_share
    if not pools["U" if urban else "R"]:
        urban = not urban
    pool = pools["U" if urban else "R"]
    state, city, size = rng.choices(pool, weights=[p[2] for p in pool] if urban else None, k=1)[0]
    urban_rural = "Urban" if urban else "Rural"
    city_tier = "Metro" if size >= 1_000_000 else "Tier 1" if size >= 200_000 else "Tier 2"
    geo_region = item["subregion"]

    return GeographicContext(
        country=chosen,
        country_code=item["code"],
        alpha3=item["alpha3"],
        numeric=item["numeric"],
        continent=item["continent"],
        subregion=item["subregion"],
        state=state,
        city=city,
        region=geo_region,
        nationality=item["nationality"],
        languages=item["languages"],
        currency=item["currency"],
        income_scale=item["income"],
        industries=item["industries"],
        platforms=item["platforms"],
        payments=item["payments"],
        transport=item["transport"],
        foods=item["foods"],
        religions=item["religions"],
        urban_rural=urban_rural,
        digital_access=reference_prior(item["code"], "internet_use_share", item["digital"]),
        cost_factor=item["cost"],
        housing_types=item["housing"],
        shopping_ecosystems=item["shopping"],
        city_tier=city_tier,
        climate=item["climate"],
        urban_share=urban_share,
    )
