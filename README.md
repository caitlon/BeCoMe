# BeCoMe

Software that helps a panel of experts turn genuine disagreement into one defensible number.

**Live: [becomify.app](https://www.becomify.app) · Docs: [docs.becomify.app](https://docs.becomify.app)**

![Python](https://img.shields.io/badge/python-3.13+-blue.svg)
![TypeScript](https://img.shields.io/badge/typescript-6.0+-blue.svg)
![FastAPI](https://img.shields.io/badge/fastapi-0.141+-green.svg)
![React](https://img.shields.io/badge/react-19+-blue.svg)
![Tests](https://img.shields.io/badge/tests-20750%20passed-brightgreen)
![Coverage](https://img.shields.io/badge/coverage-99%25-brightgreen)

## Contents

- [The problem](#the-problem)
- [How BeCoMe answers it](#how-become-answers-it)
- [One real case and two examples](#one-real-case-and-two-examples)
- [Try it](#try-it)
- [The assistant](#the-assistant)
- [Where the method comes from](#where-the-method-comes-from)
- [Project status](#project-status)
- [For developers](#for-developers)
- [How to cite](#how-to-cite)
- [License and contact](#license-and-contact)
- [References](#references)

## The problem

Ask thirteen experts how much arable land a country should convert into flood plains and you get thirteen different answers, most of them ranges rather than single numbers. The hydrologists on one Czech panel recommended converting 37 to 50 percent. The land owners, whose fields those would be, said 0 to 4. Both groups had good reasons.

The usual move is to average everything, and it fails quietly here. The plain average of that panel is about 20 percent, a figure not one of the thirteen would defend: far too little for the hydrologists, ruinous for the farmers. It is also fragile. Add one more strong opinion at either end and the answer moves again.

## How BeCoMe answers it

Each expert gives three numbers instead of one: the lowest and the highest value they still find plausible, and their best guess. That is a fuzzy triangular number, and it lets someone say "around 40, though 37 is still plausible" without claiming a precision they do not have.

The method then computes two things the panel already implies. The average shows where the opinions sit in aggregate. The median shows where the middle of the panel sits, and it barely moves when one person takes an extreme position. BeCoMe combines the two into a best compromise, and it reports half the distance between them, the maximum error, as a number in its own right.

That second number is the useful part. On the flood panel the average landed at 20.3 percent and the median at 8.3, so the compromise came out at 14.3, with a maximum error of 5.97. When the average and the median sit close together the number is small: the authors' illustrative budget example scores 2.20. A small number means the two summaries agree with each other, which is not the same as the experts agreeing. The method does not hide the gap under a single confident-looking figure. It reports it next to the result.

## One real case and two examples

The project ships the three panels from the authors' own Excel workbook. The flood panel is a real case study, the one the paper reports. The other two are examples the authors built to show the method on other kinds of input, and the workbook marks them as illustrative, fictitious data.

**Flood prevention.** 13 experts, split between hydrologists, land owners, rescue coordinators, and economists, on how much arable land to convert. The most polarized of the three, and the reason outlier resistance matters.

**COVID-19 budget support, illustrative.** A panel of 22 official roles, among them deputy ministers, the Police President, and the Chief Hygienist, estimating support for affected businesses in billions of CZK. The average and the median land close together here, although the individual proposals range widely.

**Cross-border travel, illustrative.** The same 22 roles rating pandemic travel policy on a five-point scale. It shows the method handling ordinary survey answers as well as ranges.

Every result matches the authors' own Excel workbook to within 0.001, and CI re-checks that on every pull request.

## Try it

Open [becomify.app](https://www.becomify.app), register, create a project, invite experts, and collect opinions. Nothing to install.

To calculate the three cases from a terminal instead, run the [example in the core library page](https://docs.becomify.app/dev/core/#usage-with-examples).

## The assistant

Signed-in users can ask an AI assistant how the method works and what their own project's result means. It answers from this documentation, from the published papers and the thesis behind the method, and from the data of the project it is asked about. It sees only what you see as a member of that project, and it only reads: it cannot change a project, an opinion, or an account. The models run in the EU, at OVHcloud AI Endpoints. [How the assistant works](https://docs.becomify.app/assistant/) explains how an answer is put together and why.

## Where the method comes from

I. Vrana, J. Tyrychtr, and M. Pelikán, of the Faculty of Economics and Management at the Czech University of Life Sciences Prague, published BeCoMe in *Environmental Modelling & Software*. Ekaterina Kuzmina wrote this independent implementation of that paper at the same faculty. A web application wraps it, so that people who do not write code can run a panel.

The [method description](https://docs.becomify.app/method-description/) works through the mathematics step by step, with the formulas and a complete example.

## Project status

This is an MVP: a working proof of concept rather than a finished product. The three case studies run end to end, the web application is live, and the results match the reference implementation. It is under active development and the scope is still growing.

## For developers

| Document | What it covers |
|----------|----------------|
| [Development setup](https://docs.becomify.app/development/) | Requirements, install, dependency groups, project structure |
| [Method description](https://docs.becomify.app/method-description/) | The mathematics, with worked examples |
| [Core library](https://docs.becomify.app/dev/core/) | Models, calculators, interpreters, design patterns |
| [REST API](https://docs.becomify.app/dev/api/) | Endpoints, auth flow, configuration, observability |
| [Frontend](https://docs.becomify.app/dev/frontend/) | React app, environment variables, Docker |
| [Environments](https://docs.becomify.app/environments/) | The dev, prod, and test-suite profiles, and Railway deployment |
| [Security](https://github.com/caitlon/BeCoMe/blob/prod/docs/security.md) | Authentication, tenant isolation, GDPR, database posture |
| [Quality report](https://docs.becomify.app/quality-report/) | Coverage and mutation testing |
| [Tests](https://docs.becomify.app/dev/testing/) | Suite layout and how to run it |
| [Examples](https://docs.becomify.app/dev/examples/) | The three case studies and custom data |
| [UML diagrams](https://docs.becomify.app/uml-diagrams/) | Class, sequence, and activity diagrams |

The stack is FastAPI and SQLModel on the backend, React with TypeScript and Tailwind on the frontend, PostgreSQL in the deployed environments and in local development, with SQLite as a fallback. mypy runs in strict mode, and the core library sits at 100% test coverage.

## How to cite

Cite the software and the method separately. The software is this repository, the method is the
paper it implements.

```bibtex
@software{kuzmina_become,
  author  = {Kuzmina, Ekaterina},
  title   = {{BeCoMe}: a web application for best-compromise group decision making
             with fuzzy expert opinions},
  year    = {2026},
  version = {1.0.0-beta.1},
  url     = {https://github.com/caitlon/BeCoMe},
  license = {PolyForm-Noncommercial-1.0.0}
}

@article{vrana_become_2021,
  author  = {Vrana, Ivan and Tyrychtr, Jan and Pelik{\'a}n, Martin},
  title   = {{BeCoMe}: Easy-to-implement optimized method for best-compromise group
             decision making: Flood-prevention and {COVID}-19 case studies},
  journal = {Environmental Modelling \& Software},
  volume  = {136},
  pages   = {104953},
  year    = {2021},
  doi     = {10.1016/j.envsoft.2020.104953}
}
```

GitHub also renders a Cite this repository button from [CITATION.cff](https://github.com/caitlon/BeCoMe/blob/dev/CITATION.cff), which
carries the same two entries.

## License and contact

**Licence**: [PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0/). Any noncommercial purpose is permitted. The licence names research, personal study, and use by educational institutions, public research bodies and government. Commercial use needs a separate written licence from the author.

**Citing**: see [How to cite](#how-to-cite). [NOTICE](https://github.com/caitlon/BeCoMe/blob/dev/NOTICE) sets out which part is whose.

**Copyright**: © 2025-2026 Ekaterina Kuzmina

**Contact**: Ekaterina Kuzmina, caiton@pm.me, Czech University of Life Sciences Prague.

## References

Vrana, I., Tyrychtr, J., & Pelikán, M. (2021). BeCoMe: Easy-to-implement optimized method for best-compromise group decision making: Flood-prevention and COVID-19 case studies. *Environmental Modelling & Software*, 136, 104953. https://doi.org/10.1016/j.envsoft.2020.104953

Foundational background: fuzzy logic (Zadeh 1965, and Bellman & Zadeh 1970).

All case study data is in `examples/data/`, with format specifications and provenance in [examples/data/README.md](https://github.com/caitlon/BeCoMe/blob/prod/examples/data/README.md).

Thanks to the method's authors.
