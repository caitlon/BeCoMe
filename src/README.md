# BeCoMe source code

Core implementation of the BeCoMe method for aggregating expert opinions expressed as fuzzy triangular numbers.

## Contents

- [Overview](#overview)
- [Architecture](#architecture)
    - [Layered structure](#layered-structure)
    - [Dependency flow](#dependency-flow)
- [Module descriptions](#module-descriptions)
    - [Models layer (`models/`)](#models-layer-models)
    - [Calculators layer (`calculators/`)](#calculators-layer-calculators)
    - [Interpreters layer (`interpreters/`)](#interpreters-layer-interpreters)
    - [Exception hierarchy (`exceptions.py`)](#exception-hierarchy-exceptionspy)
- [Design patterns](#design-patterns)
- [Type safety](#type-safety)
- [Importing modules](#importing-modules)
- [Dependencies](#dependencies)
- [Testing](#testing)
- [Usage with examples](#usage-with-examples)
- [Related documentation](#related-documentation)
- [Contributing](#contributing)

## Overview

Three layers handle different responsibilities. **Models** define the immutable data structures:
fuzzy numbers, expert opinions, and calculation results. **Calculators** hold the aggregation
logic for the arithmetic mean, the median, and the best compromise. **Interpreters** translate a
result into decision-making language: a Likert scale mapping and a confidence level.

The code passes mypy in strict mode and has 100% test coverage.

## Architecture

### Layered structure

```
src/
├── models/              # Domain models (Value Objects)
│   ├── fuzzy_number.py       # Fuzzy triangular number representation
│   ├── expert_opinion.py     # Expert opinion with identifier
│   └── become_result.py      # Calculation result (Pydantic model)
├── calculators/         # Calculation logic
│   └── become_calculator.py     # Main BeCoMe implementation
├── interpreters/        # Result interpretation
│   ├── agreement_level.py       # Confidence level from the maximum error
│   └── likert_interpreter.py    # Likert scale decision interpreter
├── exceptions.py        # Custom exception hierarchy
└── __init__.py         # Package marker
```

### Dependency flow

```
interpreters/
    ↓
calculators/
    ↓
models/
    ↓
exceptions.py
```

Components depend only on the layers below them, so a lower layer can be tested without the
ones above it.

## Module descriptions

### Models layer (`models/`)

#### [fuzzy_number.py](https://github.com/caitlon/BeCoMe/blob/prod/src/models/fuzzy_number.py)

`FuzzyTriangleNumber` represents a triangular fuzzy number (lower_bound, peak, upper_bound). The class validates that lower ≤ peak ≤ upper and calculates the centroid as
(lower + peak + upper) / 3. It is a frozen dataclass, so assigning to a field raises `FrozenInstanceError`.

```python
from src.models.fuzzy_number import FuzzyTriangleNumber

fuzzy = FuzzyTriangleNumber(lower_bound=10.0, peak=15.0, upper_bound=20.0)
print(fuzzy.centroid)  # 15.0

# Average multiple fuzzy numbers
other = FuzzyTriangleNumber(lower_bound=12.0, peak=18.0, upper_bound=24.0)
avg = FuzzyTriangleNumber.average([fuzzy, other])
```

#### [expert_opinion.py](https://github.com/caitlon/BeCoMe/blob/prod/src/models/expert_opinion.py)

`ExpertOpinion` pairs an expert ID with that expert's fuzzy assessment. Opinions support equality and hashing but have no ordering, so `sorted(opinions)` raises `TypeError`. To sort them, use `BeCoMeCalculator.sort_by_centroid`, which returns a new list ordered by centroid.

```python
from src.calculators.become_calculator import BeCoMeCalculator
from src.models.expert_opinion import ExpertOpinion
from src.models.fuzzy_number import FuzzyTriangleNumber

opinions = [
    ExpertOpinion("Expert1", FuzzyTriangleNumber(10.0, 15.0, 20.0)),
    ExpertOpinion("Expert2", FuzzyTriangleNumber(1.0, 2.0, 3.0)),
]
opinions_sorted = BeCoMeCalculator().sort_by_centroid(opinions)  # Expert2, then Expert1
```

#### [become_result.py](https://github.com/caitlon/BeCoMe/blob/prod/src/models/become_result.py)

`BeCoMeResult` is a Pydantic model holding the calculation outputs: best compromise (ΓΩMean), arithmetic mean (Γ), median (Ω), and maximum error (Δmax). The factory method `from_calculations()` derives the best compromise and error automatically.

```python
from src.models.become_result import BeCoMeResult
from src.models.fuzzy_number import FuzzyTriangleNumber

mean_fuzzy = FuzzyTriangleNumber(10.0, 15.0, 20.0)
median_fuzzy = FuzzyTriangleNumber(12.0, 18.0, 24.0)
result = BeCoMeResult.from_calculations(
    arithmetic_mean=mean_fuzzy, median=median_fuzzy, num_experts=22
)
print(result.best_compromise)
print(result.max_error)  # 1.5
```

### Calculators layer (`calculators/`)

#### [become_calculator.py](https://github.com/caitlon/BeCoMe/blob/prod/src/calculators/become_calculator.py)

Main BeCoMe implementation. Arithmetic mean (Γ) averages lower bounds, peaks, and upper bounds separately. Median (Ω) sorts opinions by centroid and takes the middle element, or averages the two middle elements when the count is even. Best compromise (ΓΩMean) averages mean and median component-wise. Maximum error (Δmax) is half the distance between mean and median centroids.

```python
from src.calculators.become_calculator import BeCoMeCalculator
from src.models.expert_opinion import ExpertOpinion
from src.models.fuzzy_number import FuzzyTriangleNumber

calculator = BeCoMeCalculator()
opinions = [
    ExpertOpinion("E1", FuzzyTriangleNumber(10, 15, 20)),
    ExpertOpinion("E2", FuzzyTriangleNumber(12, 18, 24)),
    ExpertOpinion("E3", FuzzyTriangleNumber(8, 13, 18)),
]
result = calculator.calculate_compromise(opinions)
```

### Interpreters layer (`interpreters/`)

#### [likert_interpreter.py](https://github.com/caitlon/BeCoMe/blob/prod/src/interpreters/likert_interpreter.py)

`LikertDecisionInterpreter` maps fuzzy number centroids to a 5-point Likert scale
(0, 25, 50, 75, 100) and generates the decision text. A centroid exactly halfway between
two points takes the lower one, and `upper_value` of the decision then holds the upper one. In every
other case `upper_value` is `None`. The Pendlers case needs this interpreter, because its experts
rated policies on an ordinal scale.

```python
from src.interpreters.likert_interpreter import LikertDecisionInterpreter
from src.models.fuzzy_number import FuzzyTriangleNumber

interpreter = LikertDecisionInterpreter()
decision = interpreter.interpret(FuzzyTriangleNumber(60.0, 75.0, 90.0))
print(decision.likert_value)  # 75
print(decision.decision_text)  # "Rather agree"
```

#### [agreement_level.py](https://github.com/caitlon/BeCoMe/blob/prod/src/interpreters/agreement_level.py)

`interpret_agreement` divides the maximum error by the width of the scale and returns an
`AgreementLevel`, which the application shows as the confidence badge. The bounds are
`HIGH_SHARE` and `MODERATE_SHARE`, both inclusive. The level says how close the mean and the
median are, not whether the experts agree, so a panel split into two camps can read high.

```python
from src.interpreters.agreement_level import interpret_agreement

level = interpret_agreement(result.max_error, scale_width=100.0)
print(level)  # high
```

### Exception hierarchy (`exceptions.py`)

`BeCoMeError` is the base. The calculator raises `EmptyOpinionsError` when the opinion list is
empty.

```python
from src.exceptions import EmptyOpinionsError

try:
    result = calculator.calculate_compromise([])
except EmptyOpinionsError as e:
    print(f"Error: {e}")
```

## Design patterns

**Value object.** `FuzzyTriangleNumber`, `ExpertOpinion`, and `LikertDecision` are frozen
dataclasses: assigning to a field raises `FrozenInstanceError`, and two objects with equal fields
are equal. All three are hashable, so they can serve as dictionary keys.

**Factory method.** `BeCoMeResult.from_calculations()` takes the arithmetic mean and the
median, then derives the best compromise and the maximum error. It keeps the construction logic
in one place.

## Type safety

Every function has type annotations, and the code passes `uv run mypy src/` in strict mode.
`src/` carries a single `type: ignore`, on `is_even` in `become_result.py`, where mypy and
Pydantic's `@computed_field` decorator disagree about the property type. Pydantic models also
validate at runtime.

## Importing modules

Use absolute paths from the project root for every import:

```python
# Correct (absolute imports)
from src.models.fuzzy_number import FuzzyTriangleNumber
from src.models.expert_opinion import ExpertOpinion
from src.models.become_result import BeCoMeResult
from src.calculators.become_calculator import BeCoMeCalculator
from src.interpreters.likert_interpreter import LikertDecisionInterpreter
from src.interpreters.agreement_level import AgreementLevel, interpret_agreement
from src.exceptions import BeCoMeError, EmptyOpinionsError

# Incorrect (absolute import without the src. prefix)
from models.fuzzy_number import FuzzyTriangleNumber  # Will fail
```

Relative imports are not used anywhere, `src/` included: ruff's `TID252` rule refuses them.

## Dependencies

Runtime requires only Python 3.13+ and `pydantic` (for `BeCoMeResult` validation). Development adds `mypy`, `pytest`, and `ruff`. The calculation logic itself uses no external libraries.

## Testing

Unit tests live in `tests/unit/` (models, calculators, interpreters). Integration tests in `tests/integration/` validate results against the original Excel implementation.

```bash
uv run pytest tests/unit/

# Run everything with coverage, then report on src/ alone
uv run pytest --cov-report=
uv run coverage report --include='src/*'
```

See [Tests](https://docs.becomify.app/dev/testing/) for details.

## Usage with examples

The example below calculates the three case studies in `examples/data/`. The flood panel is the
published case, and the budget and cross-border panels are illustrative examples of the method's
authors. Save the code as a file in the repository root and run it with `uv run python <file>`, or
paste it into `uv run python`. The core install (`uv sync`) is enough.

```python
from examples.utils.data_loading import load_data_from_txt
from src.calculators.become_calculator import BeCoMeCalculator

for case in ("budget", "floods", "pendlers"):
    opinions, _ = load_data_from_txt(f"examples/data/{case}_case.txt")
    result = BeCoMeCalculator().calculate_compromise(opinions)
    best, mean, median = result.best_compromise, result.arithmetic_mean, result.median
    print(
        f"{case}: result {best.centroid:.4f}, mean {mean.centroid:.4f}, median {median.centroid:.4f}"
    )
    print(f"  maximum error {result.max_error:.4f}")
```

```text
budget: result 48.0303, mean 50.2273, median 45.8333
  maximum error 2.1970
floods: result 14.3077, mean 20.2821, median 8.3333
  maximum error 5.9744
pendlers: result 30.6818, mean 36.3636, median 25.0000
  maximum error 5.6818
```

[Examples](https://docs.becomify.app/dev/examples/) describes the cases and the format of their files.

## Related documentation

- [Main README](https://docs.becomify.app/): project overview
- [Method description](https://docs.becomify.app/method-description/): mathematical foundation
- [Tests](https://docs.becomify.app/dev/testing/): test organization
- [Examples](https://docs.becomify.app/dev/examples/): case studies

## Contributing

New code must pass mypy strict mode, keep the data models immutable, and hold `src/` at 100%
coverage. Run all three checks before submitting:

```bash
uv run mypy src/
uv run ruff check src/
uv run pytest --cov-report= && uv run coverage report --include='src/*' --fail-under=100
```
