# BeCoMe examples

Three case studies from Czech public policy show the BeCoMe method in action. The flood study uses real expert data. The budget and cross-border studies use the illustrative data from the authors' Excel workbook.

## Contents

- [Case studies](#case-studies)
- [Data files](#data-files)
    - [Text file format](#text-file-format)
- [Custom data](#custom-data)
- [Related documentation](#related-documentation)

## Case studies

**Budget case.** An illustrative panel of 22 government roles estimated
COVID-19 budget support needs in billions of CZK. With an even expert count, this case
shows how the median averages the two middle values.

**Floods case.** Land owners, hydrologists, and rescue coordinators
disagreed sharply on flood prevention measures. The 13 experts produced highly polarized
opinions. That makes this case useful for understanding how BeCoMe handles outliers when the
expert count is odd.

**Pendlers case.** An illustrative panel rated cross-border
travel policies on a Likert scale (0, 25, 50, 75, 100). Unlike the other cases, this one uses
crisp values, where the lower bound, the peak, and the upper bound are all equal.

The [example in the core library page](https://docs.becomify.app/dev/core/#usage-with-examples)
calculates all three cases.

## Data files

The `data/` directory contains the case study data in a simple text format:

```
data/
├── README.md            # Complete dataset documentation
├── budget_case.txt      # Budget support case (22 experts)
├── floods_case.txt      # Flood prevention case (13 experts)
└── pendlers_case.txt    # Cross-border travel case (22 experts)
```

See [data/README.md](https://github.com/caitlon/BeCoMe/blob/prod/examples/data/README.md) for dataset documentation, provenance, and validation details.

### Text file format

All data files follow a standardized format:

```
CASE: CaseName
DESCRIPTION: Case description text
EXPERTS: N

# Format: ExpertID | Lower | Peak | Upper
Expert1 | 10 | 15 | 20
Expert2 | 12 | 18 | 25
...
```

Lower, Peak and Upper are the three values of the fuzzy triangular number. The authors' workbook
calls them Lower limit, Best proposal and Upper limit. In the app an expert gives them as the lowest
value, the best guess and the highest value.

## Custom data

To analyze your own expert opinions, create a text file in `data/` following the format above:

```python
from examples.utils.data_loading import load_data_from_txt
from src.calculators.become_calculator import BeCoMeCalculator

# Load data
opinions, metadata = load_data_from_txt("examples/data/your_case.txt")

# Calculate best compromise
calculator = BeCoMeCalculator()
result = calculator.calculate_compromise(opinions)

# Display results
print(f"Best Compromise: {result.best_compromise}")
print(f"Max Error: {result.max_error}")
```

## Related documentation

- [Main README](https://docs.becomify.app/): what the method does and where the docs are
- [Method description](https://docs.becomify.app/method-description/): mathematical foundation
- [Source code](https://docs.becomify.app/dev/core/): API documentation
