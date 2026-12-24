#!/usr/bin/env python3
"""Warn when a CI job takes more than half of its time limit.

A job that grows a little with every pull request is noticed on the day its limit stops it, and
then nothing can merge. The limits in ``.github/workflows/ci.yml`` are at least three times the
longest run, so an ordinary run stays under a third of its limit. Past half of it the job has
grown by half since the limit was set: this check prints a GitHub warning and adds a line to the
summary of the job. It never fails the job, so a slow runner blocks no merge.

Usage::

    python scripts/ci/check_job_time.py --started EPOCH --limit-minutes N [--summary FILE]

``EPOCH`` is what ``date +%s`` printed in the first step of the job, ``N`` its ``timeout-minutes``
and ``FILE`` the path in ``$GITHUB_STEP_SUMMARY``.
Exit status: 0 whatever the job took, 2 on bad arguments.
"""

import argparse
import sys
import time
from pathlib import Path

WARN_SHARE = 0.5


def report(seconds: float, limit_minutes: int) -> tuple[str, bool]:
    """Compare the time a job has taken with its limit.

    :param seconds: The time since the first step of the job
    :param limit_minutes: The ``timeout-minutes`` of the job
    :return: The line to print, and whether the job took more than half of the limit
    """
    minutes = seconds / 60
    share = minutes / limit_minutes
    line = f"The job took {minutes:.1f} of its {limit_minutes} minutes ({share:.0%})"
    return line, share > WARN_SHARE


def main(argv: list[str]) -> int:
    """Report the time of the running job.

    :param argv: The command-line arguments, without the program name
    :return: The exit status, always 0
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument(
        "--started", type=int, required=True, help="start of the job, epoch seconds"
    )
    parser.add_argument("--limit-minutes", type=int, required=True, help="its timeout-minutes")
    parser.add_argument("--summary", type=Path, help="Markdown file that gets the line")
    args = parser.parse_args(argv)

    line, over = report(time.time() - args.started, args.limit_minutes)
    if over:
        line += ". Find what made it grow before the limit stops it"
        print(f"::warning title=Past half of the time limit::{line}")
    else:
        print(line)
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(
                f"{'### Past half of the time limit' if over else '### Job time'}\n\n{line}.\n"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
