"""
Demo: Basic pipeline execution.

Simulates a minimal AI agent task:
  LLM fetches a paper → Kernel validates and summarizes → Kernel saves

The Kernel enforces: if summarization produces empty output, execution fails
before Save is ever called. No partial side effects.
"""

from runtime import Node, PipelineRuntime, has_keys, make_setter


def run() -> dict:
    nodes = {
        "Fetch": make_setter("Fetch", "paper", "A new systems paper on verified runtimes"),
        "Summarize": Node(
            name="Summarize",
            input_keys={"paper"},
            output_keys={"summary"},
            cin=has_keys("paper"),
            fn=lambda s: {**s, "summary": s["paper"][:20]},
            cout=lambda s: "summary" in s and len(s["summary"]) > 0,
        ),
        "Save": Node(
            name="Save",
            input_keys={"summary"},
            output_keys={"saved"},
            cin=has_keys("summary"),
            fn=lambda s: {**s, "saved": True},
            cout=has_keys("saved"),
        ),
    }
    rt = PipelineRuntime(
        nodes,
        [("Fetch", "Summarize"), ("Summarize", "Save")],
        merge_policy="overlay",
    )
    return rt.execute({}).summary()


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=2))
