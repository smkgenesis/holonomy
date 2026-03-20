from __future__ import annotations

import json
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional, Set, Tuple

from .helpers import deep_copy_state, state_hash
from .types import (
    CapabilityViolation,
    PipelineValidationError,
    Predicate,
    State,
    Status,
    Transform,
)


# ============================================================================
# Core Data Structures
# ============================================================================

@dataclass(frozen=True)
class Node:
    """
    Formal 5-tuple: N = (I, O, C_in, f, C_out)

    I   (input_keys):  required keys in state before execution
    O   (output_keys): keys the node guarantees to produce
    C_in  (cin):       input contract predicate
    f   (fn):          state transformation
    C_out (cout):      output contract predicate

    Extended fields:
        replay_safe:           safe to skip on identical input-state replay
        wait_node:             suspends execution before fn (human-in-the-loop)
        required_capabilities: abstract permissions required by this node
    """
    name: str
    input_keys: Set[str]
    output_keys: Set[str]
    cin: Predicate
    fn: Transform
    cout: Predicate
    replay_safe: bool = True
    wait_node: bool = False
    required_capabilities: Set[str] = field(default_factory=set)


@dataclass
class ExecRecord:
    node: str
    before: State
    after: Optional[State]
    status: str  # committed | failed | waiting | skipped
    detail: str = ""


@dataclass
class ResumeToken:
    """
    Serializable resume payload for waiting or failure recovery.

    state:               last valid committed state
    completed:           nodes already committed
    checkpoints:         per-node committed states
    effect_log:          node name -> input-state hash (for replay detection)
    pending_wait_node:   node at which execution paused, if any
    """
    state: State
    completed: Set[str]
    checkpoints: Dict[str, State]
    effect_log: Dict[str, str]
    pending_wait_node: Optional[str] = None

    def to_json(self) -> str:
        from .helpers import canonical_json
        payload = {
            "state": self.state,
            "completed": sorted(self.completed),
            "checkpoints": self.checkpoints,
            "effect_log": self.effect_log,
            "pending_wait_node": self.pending_wait_node,
        }
        return canonical_json(payload)

    @staticmethod
    def from_json(raw: str) -> ResumeToken:
        data = json.loads(raw)
        return ResumeToken(
            state=data["state"],
            completed=set(data["completed"]),
            checkpoints=data["checkpoints"],
            effect_log=data["effect_log"],
            pending_wait_node=data.get("pending_wait_node"),
        )


@dataclass
class RunResult:
    final_state: State
    status: Status
    history: List[ExecRecord]
    checkpoints: Dict[str, State]
    scheduler_ops: int
    completed: Set[str]
    effect_log: Dict[str, str]
    ready_order: List[str]
    resume_token: Optional[ResumeToken] = None
    message: str = ""

    def summary(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "final_state": self.final_state,
            "completed": sorted(self.completed),
            "scheduler_ops": self.scheduler_ops,
            "history_len": len(self.history),
            "ready_order": self.ready_order,
            "checkpoint_keys": sorted(self.checkpoints.keys()),
        }


# ============================================================================
# Runtime
# ============================================================================

class PipelineRuntime:
    """
    Contract-validated DAG execution kernel.

    This is Layer 0 of the Holonomy trust boundary stack.
    It enforces correctness of execution regardless of what the planner above it produces.

    Execution rule per node:
        1. Input key check
        2. Input contract check  (C_in)
        3. Candidate computation (f)
        4. Output contract check (C_out)
        5. Commit — only if all checks pass
        6. Fail-stop — no partial mutation on any failure

    Merge policies:
        replace: state := candidate  (strongest fail-stop simplicity)
        overlay: keys updated from candidate; untouched keys preserved

    Conflict policies for simultaneously-ready nodes:
        allow: do nothing
        fail:  reject if multiple ready nodes declare overlapping output_keys
    """

    def __init__(
        self,
        nodes: Dict[str, Node],
        edges: List[Tuple[str, str]],
        *,
        merge_policy: Literal["replace", "overlay"] = "replace",
        conflict_policy: Literal["allow", "fail"] = "allow",
        validate_well_formed: bool = False,
        granted_capabilities: Optional[Set[str]] = None,
    ):
        self.nodes = nodes
        self.edges = edges
        self.merge_policy = merge_policy
        self.conflict_policy = conflict_policy
        self.validate_well_formed = validate_well_formed
        self.granted_capabilities = set(granted_capabilities or set())

        self.adj: Dict[str, List[str]] = defaultdict(list)
        self.pred: Dict[str, List[str]] = defaultdict(list)

        for u, v in edges:
            if u not in nodes or v not in nodes:
                raise PipelineValidationError(f"Unknown node in edge ({u}, {v})")
            self.adj[u].append(v)
            self.pred[v].append(u)

        for n in nodes:
            self.adj.setdefault(n, [])
            self.pred.setdefault(n, [])

        self._validate_graph()
        if self.validate_well_formed:
            self._validate_well_formed_pipeline()
        self._validate_capabilities()

    # ------------------------------------------------------------------
    # Static Validation
    # ------------------------------------------------------------------

    def _validate_graph(self) -> None:
        if not self.is_dag():
            raise PipelineValidationError("Pipeline is not a DAG")

    def is_dag(self) -> bool:
        indeg = {n: 0 for n in self.nodes}
        for _, v in self.edges:
            indeg[v] += 1
        q = deque([n for n, d in indeg.items() if d == 0])
        seen = 0
        while q:
            cur = q.popleft()
            seen += 1
            for nxt in self.adj[cur]:
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    q.append(nxt)
        return seen == len(self.nodes)

    def _validate_well_formed_pipeline(self) -> None:
        """
        Conservative structural validation: for each edge (u, v), O_u must cover I_v.
        Deliberately strict — may reject pipelines that would succeed via ambient state.
        """
        for u, v in self.edges:
            if not self.nodes[u].output_keys.issuperset(self.nodes[v].input_keys):
                raise PipelineValidationError(
                    f"Pipeline not well-formed: {u} -> {v}; "
                    f"outputs {sorted(self.nodes[u].output_keys)} "
                    f"do not cover inputs {sorted(self.nodes[v].input_keys)}"
                )

    def _validate_capabilities(self) -> None:
        if not self.granted_capabilities:
            return
        for node in self.nodes.values():
            missing = node.required_capabilities - self.granted_capabilities
            if missing:
                raise CapabilityViolation(
                    f"Node {node.name} requires missing capabilities: {sorted(missing)}"
                )

    def topological_order(self) -> List[str]:
        indeg = {n: 0 for n in self.nodes}
        for _, v in self.edges:
            indeg[v] += 1
        q = deque(sorted([n for n, d in indeg.items() if d == 0]))
        order: List[str] = []
        while q:
            cur = q.popleft()
            order.append(cur)
            for nxt in sorted(self.adj[cur]):
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    q.append(nxt)
        if len(order) != len(self.nodes):
            raise PipelineValidationError("Topological sort failed; graph may contain cycle")
        return order

    # ------------------------------------------------------------------
    # Ready-set helpers
    # ------------------------------------------------------------------

    def _initial_indegree(self) -> Dict[str, int]:
        indeg = {n: 0 for n in self.nodes}
        for _, v in self.edges:
            indeg[v] += 1
        return indeg

    def ready_queue(self, completed: Optional[Set[str]] = None) -> deque:
        completed = set(completed or set())
        indeg = self._initial_indegree()
        for done in completed:
            if done not in self.nodes:
                raise PipelineValidationError(f"Completed-set references unknown node: {done}")
            for nxt in self.adj[done]:
                indeg[nxt] -= 1
        ready = [n for n, d in indeg.items() if d == 0 and n not in completed]
        return deque(sorted(ready))

    def _current_ready_set(self, indeg: Dict[str, int], completed: Set[str]) -> List[str]:
        return sorted([n for n, d in indeg.items() if d == 0 and n not in completed])

    def _check_ready_set_conflicts(self, ready: List[str]) -> Optional[str]:
        if self.conflict_policy != "fail" or len(ready) <= 1:
            return None
        seen: Dict[str, str] = {}
        for node_name in ready:
            for key in self.nodes[node_name].output_keys:
                if key in seen:
                    return (
                        f"Write conflict in ready set: key '{key}' declared by "
                        f"both {seen[key]} and {node_name}"
                    )
                seen[key] = node_name
        return None

    # ------------------------------------------------------------------
    # Replay semantics
    # ------------------------------------------------------------------

    @staticmethod
    def _can_skip_via_replay_log(node: Node, state: State, effect_log: Dict[str, str]) -> bool:
        if not node.replay_safe:
            return False
        return effect_log.get(node.name) == state_hash(state)

    # ------------------------------------------------------------------
    # State commit
    # ------------------------------------------------------------------

    def _commit_state(self, previous: State, candidate: State) -> State:
        if self.merge_policy == "replace":
            return candidate
        elif self.merge_policy == "overlay":
            committed = deep_copy_state(previous)
            for k, v in candidate.items():
                committed[k] = v
            return committed
        raise ValueError(f"Unknown merge_policy={self.merge_policy}")

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def execute(
        self,
        initial_state: State,
        *,
        resume_token: Optional[ResumeToken] = None,
        failure_inject_node: Optional[str] = None,
        max_steps: Optional[int] = None,
    ) -> RunResult:
        """
        Execute the pipeline from initial_state, or resume from a ResumeToken.

        failure_inject_node:
            Force fail-stop before the named node. Used in recovery experiments.

        max_steps:
            Defensive bound. The DAG guarantee already ensures finiteness;
            this catches infinite loops caused by bugs in node functions.
        """
        if resume_token is not None:
            state = deep_copy_state(resume_token.state)
            completed = set(resume_token.completed)
            checkpoints = deep_copy_state(resume_token.checkpoints)
            effect_log = dict(resume_token.effect_log)
        else:
            state = deep_copy_state(initial_state)
            completed = set()
            checkpoints = {}
            effect_log = {}

        history: List[ExecRecord] = []
        scheduler_ops = 0
        ready_order: List[str] = []

        indeg = self._initial_indegree()
        for done in completed:
            if done not in self.nodes:
                raise PipelineValidationError(
                    f"Resume token contains unknown completed node: {done}"
                )
            for nxt in self.adj[done]:
                indeg[nxt] -= 1

        q = deque(self._current_ready_set(indeg, completed))

        steps = 0
        while q:
            if max_steps is not None and steps >= max_steps:
                return self._fail_result(
                    state, history, checkpoints, scheduler_ops,
                    completed, effect_log, ready_order,
                    message=f"max_steps={max_steps} exceeded",
                )

            current_ready = list(q)
            conflict_msg = self._check_ready_set_conflicts(current_ready)
            if conflict_msg is not None:
                history.append(ExecRecord(
                    node="__ready_set__", before=deep_copy_state(state),
                    after=None, status="failed", detail=conflict_msg,
                ))
                return self._fail_result(
                    state, history, checkpoints, scheduler_ops,
                    completed, effect_log, ready_order, message=conflict_msg,
                )

            node_name = q.popleft()
            ready_order.append(node_name)
            scheduler_ops += 1
            steps += 1

            node = self.nodes[node_name]
            before = deep_copy_state(state)

            # Failure injection
            if failure_inject_node == node_name:
                history.append(ExecRecord(
                    node=node_name, before=before, after=None,
                    status="failed", detail="failure injected",
                ))
                token = ResumeToken(
                    state=deep_copy_state(state), completed=set(completed),
                    checkpoints=deep_copy_state(checkpoints), effect_log=dict(effect_log),
                )
                return self._fail_result(
                    state, history, checkpoints, scheduler_ops,
                    completed, effect_log, ready_order,
                    resume_token=token, message="failure injected",
                )

            # Input validation
            if not node.input_keys.issubset(state.keys()) or not node.cin(state):
                history.append(ExecRecord(
                    node=node_name, before=before, after=None,
                    status="failed", detail="input validation failed",
                ))
                return self._fail_result(
                    state, history, checkpoints, scheduler_ops,
                    completed, effect_log, ready_order,
                    message="input validation failed",
                )

            # Wait node: suspend before fn executes
            if node.wait_node:
                history.append(ExecRecord(
                    node=node_name, before=before, after=None,
                    status="waiting", detail="wait node encountered",
                ))
                token = ResumeToken(
                    state=deep_copy_state(state),
                    completed=set(completed | {node_name}),
                    checkpoints=deep_copy_state(checkpoints),
                    effect_log=dict(effect_log),
                    pending_wait_node=node_name,
                )
                return RunResult(
                    final_state=deep_copy_state(state),
                    status="waiting",
                    history=history,
                    checkpoints=checkpoints,
                    scheduler_ops=scheduler_ops,
                    completed=set(completed | {node_name}),
                    effect_log=dict(effect_log),
                    ready_order=list(ready_order),
                    resume_token=token,
                    message=f"waiting at node {node_name}",
                )

            # Replay-safe skip
            if self._can_skip_via_replay_log(node, state, effect_log):
                completed.add(node_name)
                checkpoints[node_name] = deep_copy_state(state)
                history.append(ExecRecord(
                    node=node_name, before=before, after=deep_copy_state(state),
                    status="skipped", detail="replay-safe identical input state",
                ))
            else:
                # Compute candidate — no commit yet
                candidate = node.fn(deep_copy_state(state))

                # Output validation
                if not node.output_keys.issubset(candidate.keys()) or not node.cout(candidate):
                    history.append(ExecRecord(
                        node=node_name, before=before, after=None,
                        status="failed", detail="output validation failed",
                    ))
                    return self._fail_result(
                        state, history, checkpoints, scheduler_ops,
                        completed, effect_log, ready_order,
                        message="output validation failed",
                    )

                # Commit
                state = self._commit_state(state, candidate)
                completed.add(node_name)
                checkpoints[node_name] = deep_copy_state(state)
                effect_log[node_name] = state_hash(before)
                history.append(ExecRecord(
                    node=node_name, before=before, after=deep_copy_state(state),
                    status="committed", detail="committed successfully",
                ))

            # Release successors
            for nxt in self.adj[node_name]:
                indeg[nxt] -= 1
                scheduler_ops += 1
            q = deque(self._current_ready_set(indeg, completed))

        return RunResult(
            final_state=deep_copy_state(state),
            status="completed",
            history=history,
            checkpoints=checkpoints,
            scheduler_ops=scheduler_ops,
            completed=set(completed),
            effect_log=dict(effect_log),
            ready_order=list(ready_order),
            message="execution completed",
        )

    def _fail_result(
        self,
        state: State,
        history: List[ExecRecord],
        checkpoints: Dict[str, State],
        scheduler_ops: int,
        completed: Set[str],
        effect_log: Dict[str, str],
        ready_order: List[str],
        *,
        resume_token: Optional[ResumeToken] = None,
        message: str = "",
    ) -> RunResult:
        return RunResult(
            final_state=deep_copy_state(state),
            status="failed",
            history=history,
            checkpoints=checkpoints,
            scheduler_ops=scheduler_ops,
            completed=set(completed),
            effect_log=dict(effect_log),
            ready_order=list(ready_order),
            resume_token=resume_token,
            message=message,
        )
