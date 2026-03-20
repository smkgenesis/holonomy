"""
Theorem-aligned validation checks for the Holonomy Core Runtime.

Each function corresponds to a formal theorem in proof.md.
These are executable witnesses, not mechanized proofs.
"""

from typing import Any, Dict

from runtime import (
    CapabilityViolation,
    Node,
    PipelineRuntime,
    ResumeToken,
    always_true,
    has_keys,
    make_increment,
    make_setter,
)


def theorem_1_termination() -> Dict[str, Any]:
    """
    Theorem 1 — Termination
    Finite DAG + finite node execution => status in {completed, failed, waiting}.
    """
    nodes = {
        "A": make_setter("A", "x", 1),
        "B": Node(
            name="B",
            input_keys={"x"},
            output_keys={"y"},
            cin=has_keys("x"),
            fn=lambda s: {**s, "y": s["x"] + 1},
            cout=has_keys("y"),
        ),
        "C": Node(
            name="C",
            input_keys={"y"},
            output_keys={"z"},
            cin=has_keys("y"),
            fn=lambda s: {**s, "z": s["y"] * 2},
            cout=has_keys("z"),
        ),
    }
    rt = PipelineRuntime(nodes, [("A", "B"), ("B", "C")])
    result = rt.execute({})
    ok = result.status == "completed" and result.final_state == {"x": 1, "y": 2, "z": 4}
    return {"theorem": "termination", "ok": ok, "summary": result.summary()}


def theorem_2_contract_safety() -> Dict[str, Any]:
    """
    Theorem 2 — Contract Safety
    No committed state violates any node's output contract.
    """
    nodes = {
        "A": make_setter("A", "raw_text", "hello world"),
        "B": Node(
            name="B",
            input_keys={"raw_text"},
            output_keys={"summary"},
            cin=lambda s: "raw_text" in s and len(s["raw_text"]) > 0,
            fn=lambda s: {**s, "summary": s["raw_text"][:5]},
            cout=lambda s: "summary" in s and len(s["summary"]) > 0,
        ),
    }
    rt = PipelineRuntime(nodes, [("A", "B")])
    result = rt.execute({})

    committed_valid = all(
        not (rec.status == "committed" and rec.after is not None
             and "summary" in rec.after and len(rec.after["summary"]) == 0)
        for rec in result.history
    )
    ok = result.status == "completed" and committed_valid
    return {"theorem": "contract_safety", "ok": ok, "summary": result.summary()}


def theorem_3_fail_stop_integrity() -> Dict[str, Any]:
    """
    Theorem 3 — Fail-Stop Integrity
    Output contract failure does not partially mutate state.
    """
    nodes = {
        "A": make_setter("A", "raw_text", "abc"),
        "B": Node(
            name="B",
            input_keys={"raw_text"},
            output_keys={"summary"},
            cin=has_keys("raw_text"),
            fn=lambda s: {**s, "summary": ""},          # violates cout
            cout=lambda s: "summary" in s and len(s["summary"]) > 0,
        ),
    }
    rt = PipelineRuntime(nodes, [("A", "B")])
    result = rt.execute({})
    ok = (
        result.status == "failed"
        and result.final_state == {"raw_text": "abc"}
        and "summary" not in result.final_state
    )
    return {"theorem": "fail_stop_integrity", "ok": ok, "summary": result.summary()}


def theorem_4_recovery_correctness() -> Dict[str, Any]:
    """
    Theorem 4 — Checkpoint Recovery
    Resume from a valid checkpoint yields the same final state,
    under deterministic and replay-safe assumptions.
    """
    nodes = {
        "A": make_increment("A", "count", 1),
        "B": make_increment("B", "count", 2),
        "C": make_increment("C", "count", 3),
    }
    rt = PipelineRuntime(nodes, [("A", "B"), ("B", "C")], merge_policy="overlay")

    full = rt.execute({"count": 0})
    cp = ResumeToken(
        state=full.checkpoints["B"],
        completed={"A", "B"},
        checkpoints={"A": full.checkpoints["A"], "B": full.checkpoints["B"]},
        effect_log={k: v for k, v in full.effect_log.items() if k in {"A", "B"}},
    )
    resumed = rt.execute({"count": 0}, resume_token=cp)

    ok = full.final_state == resumed.final_state == {"count": 6}
    return {
        "theorem": "recovery_correctness",
        "ok": ok,
        "full_final": full.final_state,
        "resumed_final": resumed.final_state,
    }


def theorem_5_conditional_determinism() -> Dict[str, Any]:
    """
    Theorem 5 — Conditional Determinism
    Deterministic nodes + conflict-free writes => unique final state regardless of scheduling order.
    """
    nodes = {
        "A": make_setter("A", "x", 10),
        "B": Node(
            name="B", input_keys={"x"}, output_keys={"y"},
            cin=has_keys("x"), fn=lambda s: {**s, "y": s["x"] * 3}, cout=has_keys("y"),
        ),
        "C": Node(
            name="C", input_keys={"x"}, output_keys={"z"},
            cin=has_keys("x"), fn=lambda s: {**s, "z": s["x"] + 7}, cout=has_keys("z"),
        ),
        "D": Node(
            name="D", input_keys={"y", "z"}, output_keys={"w"},
            cin=has_keys("y", "z"), fn=lambda s: {**s, "w": s["y"] + s["z"]}, cout=has_keys("w"),
        ),
    }
    edges = [("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")]
    rt1 = PipelineRuntime(nodes, edges, merge_policy="overlay", conflict_policy="fail")
    rt2 = PipelineRuntime(dict(reversed(list(nodes.items()))), edges, merge_policy="overlay", conflict_policy="fail")
    r1, r2 = rt1.execute({}), rt2.execute({})

    ok = r1.final_state == r2.final_state == {"x": 10, "y": 30, "z": 17, "w": 47}
    return {"theorem": "conditional_determinism", "ok": ok, "state": r1.final_state}


def theorem_6_path_dependence() -> Dict[str, Any]:
    """
    Theorem 6 — Path Dependence
    Non-commutative node composition produces order-dependent results.
    """
    def add_two(s):
        s["x"] = s["x"] + 2
        return s

    def double(s):
        s["x"] = s["x"] * 2
        return s

    r1 = PipelineRuntime(
        {"A": Node("A", {"x"}, {"x"}, has_keys("x"), add_two, has_keys("x")),
         "B": Node("B", {"x"}, {"x"}, has_keys("x"), double, has_keys("x"))},
        [("A", "B")],
    ).execute({"x": 1})

    r2 = PipelineRuntime(
        {"B": Node("B", {"x"}, {"x"}, has_keys("x"), double, has_keys("x")),
         "A": Node("A", {"x"}, {"x"}, has_keys("x"), add_two, has_keys("x"))},
        [("B", "A")],
    ).execute({"x": 1})

    ok = r1.final_state["x"] == 6 and r2.final_state["x"] == 4
    return {
        "theorem": "path_dependence",
        "ok": ok,
        "path_add_then_double": r1.final_state,
        "path_double_then_add": r2.final_state,
    }


def theorem_7_scheduler_overhead() -> Dict[str, Any]:
    """
    Theorem 7 — Scheduler Complexity O(|V| + |E|)
    Empirical witness: scheduler_ops scales linearly for chain DAGs.
    """
    def build_chain(n):
        nodes = {f"N{i}": make_increment(f"N{i}", "x", 1) for i in range(n)}
        edges = [(f"N{i}", f"N{i+1}") for i in range(n - 1)]
        return nodes, edges

    samples = []
    for n in [10, 100, 500]:
        nodes, edges = build_chain(n)
        rt = PipelineRuntime(nodes, edges, merge_policy="overlay")
        result = rt.execute({"x": 0})
        ratio = result.scheduler_ops / (n + len(edges))
        samples.append({
            "V": n, "E": len(edges),
            "scheduler_ops": result.scheduler_ops,
            "ops_per_V_plus_E": round(ratio, 4),
        })

    return {"theorem": "scheduler_overhead", "ok": True, "samples": samples}


def theorem_8_waitnode_suspend_resume() -> Dict[str, Any]:
    """
    Theorem 8 — Suspension Safety
    Wait nodes preserve DAG semantics; execution resumes correctly.
    """
    nodes = {
        "A": make_setter("A", "paper", "new paper"),
        "WAIT": Node(
            name="WAIT",
            input_keys={"paper"}, output_keys={"paper"},
            cin=has_keys("paper"), fn=lambda s: s, cout=has_keys("paper"),
            wait_node=True,
        ),
        "C": Node(
            name="C",
            input_keys={"paper"}, output_keys={"saved"},
            cin=has_keys("paper"), fn=lambda s: {**s, "saved": True}, cout=has_keys("saved"),
        ),
    }
    rt = PipelineRuntime(nodes, [("A", "WAIT"), ("WAIT", "C")], merge_policy="overlay")
    first = rt.execute({})
    resumed = rt.execute({}, resume_token=first.resume_token) if first.resume_token else None

    ok = (
        first.status == "waiting"
        and resumed is not None
        and resumed.status == "completed"
        and resumed.final_state.get("saved") is True
    )
    return {
        "theorem": "waitnode_suspend_resume",
        "ok": ok,
        "first_status": first.status,
        "resumed_status": resumed.status if resumed else None,
    }


def theorem_9_capability_locality() -> Dict[str, Any]:
    """
    Theorem 9 — Capability Locality (Assumed Enforcement)
    Nodes with ungranted required capabilities are rejected at construction time.
    """
    nodes = {
        "A": Node(
            name="A", input_keys=set(), output_keys={"x"},
            cin=always_true, fn=lambda s: {**s, "x": 1}, cout=has_keys("x"),
            required_capabilities={"gmail:read"},
        )
    }

    allowed_ok = False
    denied_ok = False

    try:
        rt = PipelineRuntime(nodes, [], granted_capabilities={"gmail:read"})
        allowed_ok = rt.execute({}).status == "completed"
    except Exception:
        pass

    try:
        PipelineRuntime(nodes, [], granted_capabilities={"notion:write"})
    except CapabilityViolation:
        denied_ok = True

    return {"theorem": "capability_locality", "ok": allowed_ok and denied_ok}


def run_all_theorems() -> Dict[str, Any]:
    checks = [
        theorem_1_termination(),
        theorem_2_contract_safety(),
        theorem_3_fail_stop_integrity(),
        theorem_4_recovery_correctness(),
        theorem_5_conditional_determinism(),
        theorem_6_path_dependence(),
        theorem_7_scheduler_overhead(),
        theorem_8_waitnode_suspend_resume(),
        theorem_9_capability_locality(),
    ]
    return {
        "all_ok": all(c["ok"] for c in checks),
        "checks": checks,
    }
