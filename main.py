"""
Holonomy Core Runtime — main entrypoint.

Runs theorem checks, edge case checks, and demos.

Usage:
    python main.py
"""

import json

from examples.demo_basic import run as demo_basic
from examples.demo_wait_resume import run as demo_wait_resume
from tests.test_edge_cases import run_all_edge_cases
from tests.test_theorems import run_all_theorems


def main() -> None:
    report = {
        "theorems": run_all_theorems(),
        "edge_cases": run_all_edge_cases(),
        "demo_basic": demo_basic(),
        "demo_wait_resume": demo_wait_resume(),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))

    all_ok = report["theorems"]["all_ok"] and report["edge_cases"]["all_ok"]
    print(f"\n{'ALL CHECKS PASSED' if all_ok else 'SOME CHECKS FAILED'}")


if __name__ == "__main__":
    main()
