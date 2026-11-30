# DataProfile API

A stateless FastAPI service that creates deterministic, correlated synthetic global consumer profiles. It has no authentication, accounts, jobs, database, or generated-file storage.

## Run

```powershell
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port $env:PORT
```

For local development use `uvicorn app.main:app --reload`.

## API

- `GET /health` — service status and schema version
- `GET /personas` — valid media personas and supported languages
- `GET /countries` — canonical 193-country registry (names, ISO codes, currency, languages)
- `GET /segments/definitions` — behavioural segment catalogue
- `POST /generate` — generate profiles or directly download an export (`format`: `json` or `csv`)
- `POST /segments` — generate and classify into behavioural segments
- `POST /filter` — generate then filter (demographic/behavioural/segment/country)
- `POST /compare` — compare exactly two countries (Country A + Country B)
- `POST /analytics` — chart-ready dashboard data for a (filtered) population

```json
{"count": 100, "seed": 12345, "country_mode": "specific", "country": "Japan", "age_range": [24, 45], "format": "json"}
```

`format` accepts `json` or `csv`. JSON returns metadata and `profiles`; CSV returns only the requested in-memory download. No files are created on disk. `country_mode` accepts `global` (the neutral default), `specific`, `continent`, `region`/`subregion`. An optional `countries` list selects a multi-country population (per-profile country picked with registry weights); a single-element list behaves like `country`. Country names and ISO 3166-1 alpha-2/alpha-3 codes are accepted anywhere a country is given. A country is never selected implicitly.

`view` (`full` default, `summary`) selects the complete canonical attribute set or the centrally defined core set (`CORE_PROFILE_FIELDS` in `app/schemas.py`). `scope` (`bulk` default, `individual`) with optional `profile_index` (1-based, default 1) downloads one selected person instead of the whole set. Filenames: `raven_profile_<id>.json`, `raven_profiles_summary.csv`, `raven_profiles_full_<N>.csv` where `N` is the canonical count from the registry (never hardcoded). Movie/series preferences (`preferred_movie_genres`, `preferred_music_genre`, per-topic scores) are generated automatically as profile outputs; they are never generation inputs.

## Schema and realism

Schema version `2.0` defines the canonical attribute registry (`PROFILE_COLUMNS` in `app/schemas.py`; core vs full via `CORE_PROFILE_FIELDS`). The audited canonical count is currently **492** fields, including `generation_reference_date`. Counts are derived from the registry and asserted by `tests/test_profile_completeness.py`; any legitimate change must update the registry, never pad it.

Profiles use a profile-specific hash-derived random stream, so the same seed, request configuration, profile index, and generator version always produce the same record. Latent traits (technology affinity, price sensitivity, health orientation, cultural openness, planning orientation, and others) combine with age, career, income, family, and location to produce correlated observables. Personality and entertainment taste are jointly conditioned on shared latent factors (`media_appetite`, `communal_viewing` in `app/generator.py`): the same latents tilt both the personality-anchor selection and the entertainment-persona selection, so movie/series preferences participate in persona construction feedforward — never as user inputs and never circularly. Behavioral propensities are returned as clear five-level strings—not opaque floats—such as `Not interested` through `Highly interested`, or `Never` through `Very frequently`. Only genuinely continuous quantities (screen time, streaming hours, and savings rate) remain floats.

## Geographic model and validation

`app/geography_world.py` is the canonical registry of 193 countries (ISO 3166-1 alpha-2/alpha-3/numeric, continent, subregion, nationality, currency, languages, places, industries, payments, transport, foods, religions, weights). `app/geography.py` exposes it via `country_registry()`, `resolve_country_name()` / `resolve_country_code()` (one shared name/code resolver for generation, filtering, analytics and validation) and `get_context()`, which conditions city, currency, language pool, income scale, industries and ecosystems **before** traits and income are derived — a selected country shapes the profile; it never overwrites a global one. `GET /countries` serves the registry for frontend dropdowns.

Country-conditioned generation is context-driven, not a set of hard country branches: `get_context()` selects per-country currency, language pool, payment/transport/food options, industries, platforms and housing from the registry. Numeric context priors are evidence-backed: `urban_share` and `digital_access` come from the committed World Bank WDI snapshot (`data/reference/country_reference.json`, 2025 observations, CC BY 4.0), joined by country and gated on `approved_for_generation` via `app/reference_data.py`; all other context values remain the legacy modeled assumptions. All country-specific payment, food, and vegetarian heuristics have been removed — payment preferences are driven by digital adoption and income, not country-specific hardcoding. No country is ever selected implicitly.

Every supported country is a first-class product citizen: no coverage tiers (deep/standard/core/fallback/preferred) are exposed anywhere. Per-country registry values exist internally where justified, but the API, responses and docs never present visible product tiers. The only documented geographic limitation is that city-language affinity tuning covers a small set of known metros; everywhere else a generic dominant-language weighting applies.

`app/rules.py` returns structured validation violations and a coherence score derived from those checks. It verifies lifecycle, finance, country/currency, language, payment, transport, and food constraints before a profile is returned.

Country distributions come from the committed reference tables; see "Person, place, occupation, income". No external network calls occur at generation time.

## Evidence-backed reference data (Raven layer)

`app/reference_data.py` loads the committed snapshot in `data/reference/` and exposes every prior with an explicit evidence status — **verified** (direct World Bank observation), **estimated** (documented model on verified inputs), **reference_only** (context, never a generation prior) or **missing** (documented legacy fallback applies). Missing evidence is never presented as verified, and no distribution is ever copied from one country to another.

- **Sources**: World Bank WDI API (retrieved 2026-11-17, `mrnev=1`), 19 indicators per country for 192 of 193 countries: female population share, three age bands, urban share, internet use, mobile subscriptions, Gini, unemployment, labour-force participation, ILO sector employment shares, adult literacy (reference-only), tertiary enrollment, GDP per capita (reference-only), fixed broadband (reference-only). Vatican City has no World Bank data; every accessor documents its fallback there. Provenance (source, licence, reference year, retrieval date) is embedded per record.
- **Documented derived priors** (models, not copied statistics): gender weights = female share with a Non-binary cap of 4%; age = P(65+ | 15+) from the verified age bands; income spread = damped lognormal sigma from the verified Gini; non-standard-employment probability = unemployment x 1.9 clamped [0.03, 0.38]; postgraduate tilt from gross tertiary enrollment; industry weights from ILO agriculture/industry/services shares mapped onto each country's own registry list.
- **Acquisition is reproducible**: `scripts/acquire_reference_data.py` re-fetches the raw CSVs into `data/raw/`; `scripts/normalize_reference_data.py` builds the snapshot, `coverage_matrix.json` and `source_catalogue.json`. Generation never makes network calls — it reads only the committed snapshot.
- **Coverage and QA reporting**: `scripts/coverage_report.py` writes `reports/coverage_report.md` (per-indicator coverage for all 193 countries); `scripts/batch_qa_report.py` writes `reports/batch_qa_report.md` (statistical validation, 0 invalid profiles, senior/female/urban shares tracking the priors); `scripts/before_after_comparison.py` writes `reports/before_after_comparison.md` (legacy fallbacks vs evidence-backed on identical seeds).
- **Determinism model**: geography and age draw from dedicated streams (`profile_rng(seed, index, "geo"/"age")`), so country-specific evidence priors never shift the shared personality stream — the same seed/index keeps the same archetype in every country, while ages and demographic mixes follow each country's verified structure. Same-seed cross-country ages may therefore differ by design; determinism within a schema version is unchanged and tested.

## Test

```powershell
pytest -q
```

## Person, place, occupation, income (schema 2.0)

`app/economy.py` draws age and sex, education, labour status, ISCO-08 occupation, ISIC industry, hours, informality,
pay and household from country tables in `data/reference/labour_reference.json` (ILOSTAT, World Bank, UN DESA).
Places come from GeoNames (`data/reference/places.json`, CC BY 4.0) and regions from UN M49. Choices without a
published source are listed in `data/reference/model_assumptions.json`.

- Wages: national median employee earnings, occupation/sex/age/education/industry/urban relativities, earnings Gini.
  Self-employment is fitted to ILO labour-income deciles. GDP and GNI are not used as pay proxies.
- Each country lists its `estimated` tables (average of its five most similar publishing countries, judged on
  agriculture, self-employment, urbanisation, internet use and life expectancy) and the survey `years`.
- Cuba, North Korea and Venezuela publish no usable price conversion: their local amounts are unverified.
- Pay is gross. City-level wage premia beyond urban/rural, pension and benefit levels, saving propensity and home
  ownership have no worldwide source and are assumptions.
- `country_sampling`: `balanced` (default) or `population`.

Refresh: `python scripts/acquire_labour_data.py`, then `python scripts/build_labour_reference.py`.
Validate: `python scripts/before_after_comparison.py` (5 seeds) and `pytest tests/test_population.py`.

Removed in 2.0: `urban_rural`, `neighborhood_type`, `population_segment`, `relationship_status`, `siblings_count`,
`highest_degree`, `academic_orientation`, `education_quality`, `cultural_context`, `transport_infrastructure`, and the
`commerce_food_delivery`, `finance_upi_payment`, `home_home_ownership`, `home_rental_living`, `home_smart_home` score
groups. Added: `labour_force_status`, `informal_employment`, `isco_code`, `isic_section`, `income_source`,
`household_earners`, `m49_code`. `monthly_savings` may be negative.

## Profile coherence

Relationships are probabilistic plausibility models, never rigid rules. Unusual but realistic profiles remain possible.

- **Life stage** (`app/coherence.py::resolve_life_stage`) reconciles the age anchor with years of experience, career level and employment status. A senior professional with 8+ years of experience is usually labelled `Established Professional` or higher rather than `Early Career`, but the early label keeps a small non-zero probability. Student/retired anchors are unchanged.
- **Career pathway**: new `professional_training` column (e.g. `Professional certification`, `Vocational training`, `On-the-job advancement`, `Management certification`, `No formal additional training`) explains non-traditional routes such as `School education` + `Leadership` via long experience. No education gate is imposed on any career.
- **Occupation specificity**: `occupation` is an ISCO-08 unit group and `job_function` its minor group.
- **Language geography**: `choose_language` boosts locally dominant languages where known (Hyderabad, Bengaluru, Mumbai affinities) with a generic dominant-first fallback for all other countries, plus an 8% migration draw so combinations such as `Mumbai + Tamil` stay valid. A validation guard ensures gender values can never appear in language fields.
- **Finance**: new `financial_support_source` column (`Family support`, `Scholarship/stipend`, `Self-funded`, `Pension/savings`, `None`). Zero personal income no longer implies zero spending: supported students usually show scaled non-zero expenses with zero savings; validation accepts this combination.
- **Date of birth**: `generation_reference_date` is recorded in every profile. DOBs are calendar-aware samples that produce the stated completed age on that date, including leap-day handling. Set `GENERATION_REFERENCE_DATE=YYYY-MM-DD` to reproduce a historical run.
- **Housing tenure**: `living_arrangement` describes the residence; `home_ownership` describes personal tenure. Family-home residents are `Not owner`, avoiding a false owner/renter claim.
- **Trait representation**: behavioural traits are intentionally five-level categorical labels (for example `Technology leading` and `Price sensitive`), not numeric API scores. The schema now declares them truthfully as categories.

## Behavioural segmentation

`app/segmentation.py` assigns every profile to exactly one segment of the **generated synthetic population** (not a claim about real customers) via deterministic scoring over existing behavioural attributes — no ML dependencies:

| segment_id | segment_name | Defining traits |
|---|---|---|
| `deliberate_researcher` | Deliberate Researcher | High research/comparison/analytical, slow decisions, low impulse |
| `price_conscious_evaluator` | Price-Conscious Evaluator | High price/discount sensitivity, low premium preference |
| `brand_loyal_buyer` | Brand-Loyal Buyer | High brand loyalty/trust, recommendation dependence |
| `impulse_oriented_buyer` | Impulse-Oriented Buyer | High impulse/fast decisions, low planning/research |
| `balanced_mixed` | Balanced/Mixed Behaviour | Mostly Moderate behaviours, no extreme tendency |

```json
{"generation": {"count": 200, "seed": 42, "country": "India"}}
```

`POST /segments` returns `{total_profiles, segments: [{segment_id, segment_name, description, profile_count, percentage, defining_characteristics}], profiles}` where each profile carries derived `behavioural_segment` / `behavioural_segment_name` keys. `GET /segments/definitions` returns the segment catalogue.

## Filtering

`POST /filter` generates a population from `generation` (same fields as `/generate`) and filters it without touching generation dependencies:

```json
{"generation": {"count": 500, "seed": 1, "country": "India"},
 "filters": {"age_min": 25, "age_max": 35, "price_sensitivity": "Highly price sensitive",
             "behavioural_segment": "deliberate_researcher"}}
```

Supported filters: `age_min`/`age_max`, `gender`, `country` (single value or list with OR semantics, e.g. `{"country": ["IN", "SA", "AE"]}`), `education`, `employment_status`, `career_level`, `income_band`, `research_intensity`, `comparison_behaviour`, `purchase_intent` (median of commerce purchase-intent scores), `price_sensitivity`, `brand_loyalty`, `decision_speed`, `planning_behaviour`, `impulse_buying`, `behavioural_segment`. Invalid values return `422` with the valid options; empty matches return `matched_count: 0` (not an error). Filter logic lives in `app/filtering.py::apply_filters` (`FILTER_REGISTRY` extends it without endpoint changes).

## Population comparison

`POST /compare` accepts **exactly two** labelled populations, each pinned to one explicitly selected country, and returns normalised distributions. `0`, `1` or `3+` populations, missing countries and duplicate countries are rejected with `422`:

```json
{"populations": [{"label": "India", "generation": {"count": 1000, "seed": 7, "country": "India"}},
                 {"label": "Saudi Arabia", "generation": {"count": 1000, "seed": 7, "country": "Saudi Arabia"}}]}
```

Response: `{populations: {label: {n}}, demographics: [...], behavioural: [...], segments: {...}}`. Each dimension entry is `{dimension, categories, populations: {label: {n, counts, percentages}}}` covering age/gender/education/employment/career/income, eight behavioural attributes, and segment distribution. Logic lives in `app/comparison.py::compare_populations`. Comparisons are descriptive only; no causal claims are made.

## Analytics for frontend graphs

`POST /analytics` accepts `{generation, filters}` (same generation fields as `/generate`, including `countries`; same filters as `/filter`) and returns chart-ready data computed by `app/analytics.py::compute_analytics` over the filtered in-memory population:

```json
{"generation": {"count": 1000, "seed": 7, "country": "Saudi Arabia"},
 "filters": {"age_min": 25, "age_max": 40}}
```

Response sections (categorical data as `[{label, count}]` bar-ready lists; no images are rendered server-side):

1. **overview** — total, mean/median/min/max age, mean/median income **with its currency** (largest currency group), employment rate + distribution, dominant education/segment, country/city counts.
2. **demographics** — age buckets, gender, education, employment, career level, experience buckets.
3. **geography** — country/state/city distributions (state/city top 15; no maps — no coordinates exist).
4. **financial** — currency-neutral `income_bands`, per-currency income/expense stats, expense-to-income ratio buckets, `income_vs_expenses` scatter (capped at 500 deterministic points). Raw values are **never pooled across currencies**; cross-country views must use bands or per-currency figures.
5. **behavioural** — research, comparison, price sensitivity, purchase intent (commerce median), brand loyalty, decision speed, planning, impulse, discount, information seeking, risk tolerance.
6. **segments** — reuses `summarize_segments` (no second algorithm).
7. **relationships** — numeric pairs as `{sample_size, points, correlation, method: "spearman"}` plus grouped means (education→research, career→intent). Associations within synthetic data only — never causality.
8. **data_quality** — missing values, duplicate IDs, invalid categories, nulls, inconsistency counts (age/experience, career/life-stage, income/expense, gender/language mapping), segment and country coverage, and a transparent `data_quality_score = 100 * (1 - failed_checks / (n * 7))` (a consistency score, **not** accuracy).

Empty populations return zeroed structures (score `null`); missing fields are counted, never crash. Single-pass aggregation with O(n log n) sorts; no heavy dependencies.

## Synthetic assumptions (explicit)

- Region/places, language lists, currency, digital access and ecosystem lists are **synthetic modelling assumptions** for behavioural simulation, not sourced official statistics — except ISO 3166-1 codes/names, which follow the standard.
- Demographic, settlement, digital, employment and income-spread priors now come from the committed World Bank WDI snapshot (`data/reference/country_reference.json`, 2025 retrieval, CC BY 4.0) with per-record provenance and explicit evidence statuses — see the *Evidence-backed reference data* section above. Verified coverage spans 192 of 193 countries for the core priors (Vatican City is explicitly `missing`); reference-only records (literacy, nominal GDP, fixed broadband) never act as generation priors. The legacy registry context values remain the documented fallback where evidence is absent (`legacy_unverified`), never presented as statistics.
- No external data is read at generation or startup time. Firecrawl was used only for one-time development research. Production generation reads the committed metadata snapshot and makes no network calls. Calibration of the remaining catalog indicators (age, education, household structure, payments, transport, media) remains future work.

## Performance and limits

Run `python scripts/benchmark.py` on the target host before setting a deployment budget; it reports separate generation, analytics, JSON/CSV export, response-size, and peak-memory figures. A local Windows/CPython 3.12 run (three fixed-seed trials, without tracing in the timing loop) measured median generation at 0.563s for 100 profiles, 5.486s for 500, and 14.587s for 2,000; the 2,000-profile JSON/CSV payloads were about 52.0MB/12.1MB before gzip. Interactive guidance: ≤300 profiles for instant UI; ≤2,000 per request by default (`MAX_PROFILES_PER_REQUEST`, raisable deliberately where the deployment allows). Concurrency is safe (per-profile RNG streams, no shared mutable state) but CPU-bound: use multiple uvicorn workers for parallel throughput, not threads.

Exact duplicate detection uses a hash set over the behavioural signature. Near-duplicate checking is deterministic and runs at every supported batch size against the preceding 80 signatures, with O(N × 80 × D) time and O(80 × D) additional memory for D signature fields. It is a bounded local diagnostic, not an all-pairs similarity claim.

## Known limitations

- Behavioural segments and synthetic comparisons describe **model-generated synthetic populations**, not empirical claims about real populations.
- No user-controlled distribution enforcement (e.g. exact age-band percentages) and no causal scenario simulation (e.g. price-change response) are implemented; new services are isolated so these can be added later without rewriting the generator.
- City-language affinities are modelled for a small set of known cities; elsewhere a generic dominant-language weighting applies.
- Same-seed outputs changed between schema `1.0` and `1.1` where coherence required new draws; determinism within each schema version (same seed + configuration, including reference date) is preserved and tested.
- Schema `1.2` adds `generation_reference_date` and corrects metadata for categorical trait labels; clients that validate profile columns strictly must accept this added field and `Not owner` for `home_ownership`.

## Global country parity

Every registered country (193, ISO 3166-1) receives equal technical support:

- Every country can be selected individually, in global mode, in multi-country mode, and in comparisons.
- Every country uses the same profile schema (492 columns), generation pipeline, validation standards, and analytics capabilities.
- Every country has a valid baseline context built from `geography_world.py` registry values (currency, language, payments, transport, food, housing, etc.).
- 137 of 193 countries have evidence-backed `urban_population_share` and/or `internet_use_share` from World Bank WDI/ITU. The remaining 56 countries use documented legacy fallback values — no country is excluded or assigned fabricated statistics.
- Metadata coverage is tracked separately from generated-sample quality in the `/analytics` `metadata_coverage` section.
- Country-specific payment/food/vegetarian heuristics have been removed; behavior is driven by context values and traits, not country name conditionals.
- Parity is enforced by `tests/test_global_parity.py` (228 tests iterating through all 193 countries), verifying resolution, context, generation, validation, comparison, determinism, and analytics for every country.

