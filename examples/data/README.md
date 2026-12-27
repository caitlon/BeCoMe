# Case study datasets

Three expert-opinion datasets from the workbook of the method's authors. The flood panel is a real case study. The budget and cross-border panels are illustrative examples set in COVID-19 pandemic planning. Each one demonstrates a different aspect of the BeCoMe method.

| Dataset | Experts | Type | Key feature |
|---------|---------|------|-------------|
| [budget_case.txt](budget_case.txt) | 22 (even) | Fuzzy intervals | Mean and median close |
| [floods_case.txt](floods_case.txt) | 13 (odd) | Fuzzy intervals | Polarized opinions |
| [pendlers_case.txt](pendlers_case.txt) | 22 (even) | Likert scale | Crisp values |

## Contents

- [File format](#file-format)
- [Datasets](#datasets)
    - [Budget case](#budget-case)
    - [Floods case](#floods-case)
    - [Pendlers case](#pendlers-case)
- [Loading data](#loading-data)
- [Data quality](#data-quality)
- [Provenance](#provenance)
- [Limitations](#limitations)
- [Related documentation](#related-documentation)

## File format

```
CASE: CaseName
DESCRIPTION: Scenario description
EXPERTS: N

# Format: ExpertID | Lower | Peak | Upper
Expert1 | 10 | 15 | 20
Expert2 | 12 | 18 | 25
```

**Lower**, **Peak** and **Upper** are the three values of the fuzzy triangular number. The authors' workbook calls them Lower limit, Best proposal and Upper limit. In the app an expert gives them as the lowest value, the best guess and the highest value. Constraint: Lower ≤ Peak ≤ Upper. For Likert scale data, all three values are equal.

## Datasets

### Budget case

The illustrative panel estimates COVID-19 budget support needs (0-100 billion CZK). The 22 roles include deputy ministers from multiple ministries, the Police President, Fire Rescue Director, and Chief Hygienist.

Opinions vary by role: the Interior role proposes higher support (60-90 billion), and
the Education role lower (15-60 billion, peaking at 40). With an even expert count, the
median calculation averages the two middle values.

```
Chairman | 40 | 70 | 90
Deputy Minister of MI | 60 | 90 | 90
Deputy Minister of MEYS | 15 | 40 | 60
```

### Floods case

Experts debated what percentage of arable land should be converted for flood prevention. The 13
participants held sharply divided views: hydrologists, land owners, rescue coordinators, and
economists.

Hydrologists recommended 37-50% reduction. Land owners proposed 0-4%. That polarization makes the Floods case useful for demonstrating BeCoMe's outlier resistance.
With an odd expert count, the median is the middle element after sorting.

```
Hydrologist 1 | 37 | 42 | 47
Land owner 1 | 2 | 3 | 4
Land owner 2 | 0 | 0 | 2
```

### Pendlers case

The illustrative panel rates whether cross-border commuters should be allowed to travel during pandemic restrictions. Unlike other cases, responses use a Likert scale: 0 (strongly disagree), 25, 50, 75, 100 (strongly agree).

The Foreign Affairs role strongly supports travel (100). The Interior and Defense roles oppose it (0). The panel leans toward disagreement: 14 of 22 answer 0 or 25, with "rather disagree" (25) the most common at 10. Likert values
are crisp, so Lower = Peak = Upper.

```
Deputy Minister of MFA | 100 | 100 | 100
Deputy Minister of MI | 0 | 0 | 0
Deputy Minister of MF | 50 | 50 | 50
```

## Loading data

```python
from examples.utils.data_loading import load_data_from_txt

opinions, metadata = load_data_from_txt("examples/data/budget_case.txt")

print(metadata["case"])  # "Budget"
print(len(opinions))  # 22
print(opinions[0].expert_id)  # "Chairman"
print(opinions[0].opinion)  # FuzzyTriangleNumber(40, 70, 90)
```

## Data quality

The loader and the integration tests validate each dataset for:
- Format compliance (header structure, pipe-separated values, UTF-8)
- Fuzzy number constraint (Lower ≤ Peak ≤ Upper)
- Numerical precision against original Excel calculations (tolerance: 0.001)

The expected results live in [../../tests/reference/](../../tests/reference/), and the tests
that compare against them are in
[../../tests/integration/test_excel_reference.py](../../tests/integration/test_excel_reference.py).

## Provenance

All three datasets come from the BeCoMe-FuzzyDecisionTool workbook by I. Vrana and J. Tyrychtr. The flood panel is the real case study the authors published. The workbook marks the budget and cross-border panels as illustrative, fictitious data that are not the result of any research. Their identifiers are roles, for example "Deputy Minister of MI", not people.

## Limitations

- Small samples (13-22 experts), not large-scale surveys
- A Czech policy context, which may not generalize
- Only the floods panel is real data, and the other two are illustrative
- Floods case reflects stakeholder conflict, not objective risk assessment

## Related documentation

- [examples/README.md](../README.md): the three cases and the file format
- [docs/method-description.md](../../docs/method-description.md): mathematical foundation
- [Main README](../../README.md): project overview and citation info
