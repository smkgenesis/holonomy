"""
Demo: Human-in-the-loop suspend and resume.

Simulates an agent pipeline that pauses for human approval before
committing a side effect (Save). The Kernel suspends cleanly, issues a
ResumeToken, and resumes from exactly that point.

This models the Holonomy trust boundary for human oversight:
  - No side effects occur before approval.
  - The resumed execution is identical to a fresh run from that checkpoint.
"""

from runtime import Node, PipelineRuntime, has_keys, make_setter


def run() -> dict:
    nodes = {
        "Fetch": make_setter("Fetch", "paper", "A new systems paper on verified runtimes"),
        "Approve": Node(
            name="Approve",
            input_keys={"paper"},
            output_keys={"paper"},
            cin=has_keys("paper"),
            fn=lambda s: s,
            cout=has_keys("paper"),
            wait_node=True,
        ),
        "Save": Node(
            name="Save",
            input_keys={"paper"},
            output_keys={"saved"},
            cin=has_keys("paper"),
            fn=lambda s: {**s, "saved": True},
            cout=has_keys("saved"),
        ),
    }
    rt = PipelineRuntime(
        nodes,
        [("Fetch", "Approve"), ("Approve", "Save")],
        merge_policy="overlay",
    )

    first = rt.execute({})
    second = rt.execute({}, resume_token=first.resume_token) if first.resume_token else None

    return {
        "phase_1": first.summary(),
        "phase_2": second.summary() if second else None,
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=2))
