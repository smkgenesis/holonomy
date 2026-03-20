"""
Edge cases, boundary conditions, and counterexamples for the Holonomy Core Runtime.
"""

import random
import time
from typing import Any, Dict, List, Tuple

from runtime import (
    Node,
    PipelineRuntime,
    PipelineValidationError,
    has_keys,
    make_increment,
    make_setter,
)


def edge_cycle_rejected() -> Dict[str, Any]:
    """Non-DAG (cycle) must be rejected at construction time."""
    nodes = {"A": make_setter("A", "x", 1), "B": make_setter("B", "y", 2)}
    try:
        PipelineRuntime(nodes, [("A", "B"), ("B", "A")])
        ok = False
    except PipelineValidationError:
        ok = True
    return {"case": "cycle_rejected", "ok": ok}


def edge_missing_input_fails() -> Dict[str, Any]:
    """Node requiring a key not in state must fail-stop."""
    nodes = {
        "B": Node(
            name="B", input_keys={"missing"}, output_keys={"y"},
            cin=has_keys("missing"), fn=lambda s: {**s, "y": 1}, cout=has_keys("y"),
        )
    }
    result = PipelineRuntime(nodes, []).execute({})
    return {"case": "missing_input_fails", "ok": result.status == "failed"}


def edge_strict_well_formed_rejected() -> Dict[str, Any]:
    """Well-formed validation must reject edges where O_u does not cover I_v."""
    nodes = {
        "A": make_setter("A", "x", 1),
        "B": Node(
            name="B", input_keys={"x", "y"}, output_keys={"z"},
            cin=has_keys("x", "y"), fn=lambda s: {**s, "z": s["x"] + s["y"]}, cout=has_keys("z"),
        ),
    }
    try:
        PipelineRuntime(nodes, [("A", "B")], validate_well_formed=True)
        ok = False
    except PipelineValidationError:
        ok = True
    return {"case": "strict_well_formed_rejected", "ok": ok}


def edge_failure_recovery_via_token() -> Dict[str, Any]:
    """Resume from a failure-injected token must yield the same result as a clean run."""
    nodes = {
        "A": make_increment("A", "count", 1),
        "B": make_increment("B", "count", 2),
        "C": make_increment("C", "count", 3),
    }
    rt = PipelineRuntime(nodes, [("A", "B"), ("B", "C")], merge_policy="overlay")

    failed = rt.execute({"count": 0}, failure_inject_node="C")
    resumed = rt.execute({"count": 0}, resume_token=failed.resume_token) if failed.resume_token else None
    fresh = rt.execute({"count": 0})

    ok = resumed is not None and resumed.final_state == fresh.final_state == {"count": 6}
    return {"case": "failure_recovery_via_token", "ok": ok}


def counterexample_determinism_fails_under_conflict() -> Dict[str, Any]:
    """
    Counterexample for Theorem 5:
    When multiple ready nodes write the same key, the result is
    scheduler-order dependent. conflict_policy='fail' must detect and reject this.
    conflict_policy='allow' runs but produces tie-breaking-dependent output.

    This witnesses the necessity of the conflict-free assumption in Theorem 5.
    """
    nodes = {
        "A": make_setter("A", "seed", 0),
        "P": Node("P", {"seed"}, {"x"}, has_keys("seed"), lambda s: {**s, "x": 1}, has_keys("x")),
        "Q": Node("Q", {"seed"}, {"x"}, has_keys("seed"), lambda s: {**s, "x": 2}, has_keys("x")),
        "M": Node("M", {"x"}, {"done"}, has_keys("x"), lambda s: {**s, "done": s["x"]}, has_keys("done")),
    }
    edges = [("A", "P"), ("A", "Q"), ("P", "M"), ("Q", "M")]

    # conflict_policy="fail" must detect the write conflict on key "x"
    fail_result = PipelineRuntime(
        nodes, edges, merge_policy="overlay", conflict_policy="fail"
    ).execute({})
    conflict_detected = fail_result.status == "failed"

    # conflict_policy="allow" runs but result is tie-breaking dependent
    allow_result = PipelineRuntime(
        nodes, edges, merge_policy="overlay", conflict_policy="allow"
    ).execute({})
    allowed_ran = allow_result.status == "completed"

    ok = conflict_detected and allowed_ran
    return {
        "case": "general_determinism_counterexample",
        "ok": ok,
        "conflict_policy_fail_detected": conflict_detected,
        "conflict_policy_allow_result": allow_result.final_state,
    }


# ============================================================================
# Stress Test
# ============================================================================

def _random_dag_edges(num_nodes: int, edge_prob: float, seed: int) -> List[Tuple[str, str]]:
    rng = random.Random(seed)
    names = [f"N{i}" for i in range(num_nodes)]
    return [
        (names[i], names[j])
        for i in range(num_nodes)
        for j in range(i + 1, num_nodes)
        if rng.random() < edge_prob
    ]


def stress_random_dags() -> Dict[str, Any]:
    """Stress: random DAGs of varying sizes must always terminate."""
    samples = []
    ok = True
    for n in [20, 50, 100]:
        edges = _random_dag_edges(n, edge_prob=min(0.08 + 2 / max(n, 2), 0.35), seed=n)
        names = [f"N{i}" for i in range(n)]
        nodes = {
            name: Node(
                name=name, input_keys={"acc"}, output_keys={"acc"},
                cin=has_keys("acc"),
                fn=lambda s, d=(i % 5) + 1: {**s, "acc": s["acc"] + d},
                cout=has_keys("acc"),
            )
            for i, name in enumerate(names)
        }
        # Sources need no predecessors — ensure acc is always available
        indeg = {name: 0 for name in names}
        for _, v in edges:
            indeg[v] += 1

        rt = PipelineRuntime(nodes, edges, merge_policy="overlay", conflict_policy="allow")
        start = time.time()
        result = rt.execute({"acc": 0})
        elapsed_ms = round((time.time() - start) * 1000, 3)
        samples.append({
            "n": n, "status": result.status,
            "scheduler_ops": result.scheduler_ops, "elapsed_ms": elapsed_ms,
            "completed": len(result.completed),
        })
        if result.status not in {"completed", "failed", "waiting"}:
            ok = False

    return {"suite": "stress_random_dags", "ok": ok, "samples": samples}


def run_all_edge_cases() -> Dict[str, Any]:
    checks = [
        edge_cycle_rejected(),
        edge_missing_input_fails(),
        edge_strict_well_formed_rejected(),
        edge_failure_recovery_via_token(),
        counterexample_determinism_fails_under_conflict(),
    ]
    stress = stress_random_dags()
    return {
        "all_ok": all(c["ok"] for c in checks) and stress["ok"],
        "checks": checks,
        "stress": stress,
    }
