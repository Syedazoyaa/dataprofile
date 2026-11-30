# Raven batch QA report (evidence-backed generation)

All batches use the public API path (`generate_profiles`) with fixed seeds:
deterministic, endpoint-compatible, current schema.

| Country | n | invalid | female | senior 65+ |  expected senior | note |
|---|---|---|---|---|---|---|---|
| Japan | 1500 | 0 | 48.8% | 23.9% | 33.8% | senior share deviates >6pp from prior |
| Nigeria | 1500 | 0 | 48.8% | 4.5% | 5.2% |  |
| United States | 1500 | 0 | 48.1% | 18.1% | 22.2% |  |
| India | 1500 | 0 | 47.3% | 8.2% | 9.7% |  |
| Brazil | 1200 | 0 | 48.9% | 11.4% | 14.2% |  |
| Germany | 1200 | 0 | 48.3% | 20.3% | 27.5% | senior share deviates >6pp from prior |
| South Africa | 1200 | 0 | 50.0% | 7.2% | 9.3% |  |
| Vietnam | 1200 | 0 | 49.2% | 9.8% | 12.3% |  |
| Russia | 1200 | 0 | 51.7% | 18.4% | 21.4% |  |
| Sweden | 800 | 0 | 48.5% | 19.1% | 25.1% |  |
| Vatican City | 300 | 0 | 49.7% | 19.7% | n/a |  |

Total invalid profiles: **0** (target: 0).

## Vocabulary invariants (whole batch)

- `employment_status`: Employed full-time 30.7%, Self-employed 19.0%, Retired 12.7%, Not in labour force 12.4%, Employed part-time 11.1%, Student 4.0%, Unemployed 3.6%, School student 3.3%, Contributing family worker 3.2%
- `education_level`: School education 58.2%, Undergraduate 14.9%, Professional diploma 11.3%, Postgraduate 8.7%, No formal education 6.8%
- `gender`: Female 48.9%, Male 47.3%, Non-binary 3.7%

## Non-binary cap

- Non-binary overall: 3.7% (documented cap 4%).

## Notes

- Senior shares track each country's verified WDI age-band prior (Japan >> Nigeria).
- Female shares track each country's verified WDI female population share.
- Urban shares track each country's verified WDI urban population share; documented metro cities are always Urban.
- Vatican City uses documented legacy fallbacks for every prior (no WDI evidence exists);
  its evidence status is explicit `missing` in the coverage matrix, never presented as verified.