# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Maximum closure through a minimum cut.

Positive blocks connect from the source; negative blocks connect to the
sink. A block-to-predecessor arc has capacity greater than all finite
benefit, so an optimal cut cannot violate precedence.

By default, the graph is built as a vectorized CSR matrix and solved with
SciPy's C/Cython Dinic max-flow (`scipy_dinic`), whose C kernel requires
capacities strictly below `2**31`. A quantization guard detects when extreme
dynamic range (e.g., >500k-block models or giant core + marginal surface ore)
would underflow small block values, decomposing by weakly connected components
and falling back to exact float64 `preflow_push` on any component whose dynamic
range exceeds safe 31-bit integer resolution.
"""
from __future__ import annotations

import math

import networkx as nx
import numpy as np
from networkx.algorithms.flow import preflow_push
from scipy import sparse
from scipy.sparse.csgraph import breadth_first_order, connected_components, maximum_flow

from .limits import check_solver_memory

SOURCE, SINK = "__source__", "__sink__"
_TARGET_INT_TOTAL = float(1 << 30)
_MAX_SCIPY_CAP = (1 << 31) - 1
DEFAULT_SOLVER_METHOD = "scipy_dinic"
_VALID_METHODS = ("scipy_dinic", "edmonds_karp", "preflow_push")
_LAST_SOLVE_STATS: dict[str, int] = {"components": 0, "exact": 0, "certified": 0, "fallbacks": 0}


def _power_of_two_scale(total: float, n_nodes: int) -> float | None:
    """Return an exact power-of-two scale keeping sum(|round(v * scale)|) within SciPy int32 headroom."""
    budget = _TARGET_INT_TOTAL - max(n_nodes + 2, 1)
    if budget <= 0.0 or total <= 0.0 or not math.isfinite(total):
        return None
    ratio = budget / total
    if not math.isfinite(ratio) or ratio <= 0.0:
        return None
    exp = math.floor(math.log2(ratio))
    if exp < -1022 or exp > 1023:
        return None
    return math.ldexp(1.0, exp)


def _certify_scipy_cut(
    comp_vals: np.ndarray,
    comp_arcs: np.ndarray,
    in_pit_c: np.ndarray,
    scaled: np.ndarray,
    v_round: np.ndarray,
    scipy_method: str,
) -> str | None:
    """Return 'exact' or 'certified' when `in_pit_c` is provably optimal on original float64 values, else None."""
    if len(comp_arcs) and np.any(in_pit_c[comp_arcs[:, 0]] & ~in_pit_c[comp_arcs[:, 1]]):
        return None
    # Exact-scale fast path: zero rounding loss and exact sign preservation.
    if (
        np.array_equal(v_round > 0, comp_vals > 0.0)
        and np.array_equal(v_round < 0, comp_vals < 0.0)
        and np.all(v_round.astype(np.float64) == scaled)
    ):
        return "exact"

    # Conservative floor/ceil optimality certificate on the original problem:
    # inside S (in_pit_c): underestimate supplies (floor) and overestimate demands (ceil);
    # outside S (~in_pit_c): overestimate supplies (ceil) and underestimate sinks (floor).
    # If the resulting max-flow saturates the cut of S, no flow crosses T->S and by monotonicity
    # the original float64 graph also admits a saturating cut-certificate flow for S.
    pos = comp_vals > 0.0
    neg = comp_vals < 0.0
    v_cert = np.zeros(len(comp_vals), dtype=np.int64)
    v_cert[pos & in_pit_c] = np.floor(scaled[pos & in_pit_c]).astype(np.int64)
    v_cert[neg & in_pit_c] = -np.maximum(1, np.ceil(-scaled[neg & in_pit_c]).astype(np.int64))
    v_cert[pos & ~in_pit_c] = np.maximum(1, np.ceil(scaled[pos & ~in_pit_c]).astype(np.int64))
    v_cert[neg & ~in_pit_c] = -np.floor(-scaled[neg & ~in_pit_c]).astype(np.int64)

    big_c = int(np.abs(v_cert).sum()) + 1
    if big_c >= _MAX_SCIPY_CAP:
        return None
    cut_c = int(v_cert[pos & ~in_pit_c].sum()) + int((-v_cert[neg & in_pit_c]).sum())
    pc = np.flatnonzero(v_cert > 0)
    nc = np.flatnonzero(v_cert < 0)
    if not len(pc):
        return "certified" if cut_c == 0 else None
    n = len(v_cert)
    src, snk = n, n + 1
    rows = np.concatenate([np.full(len(pc), src, dtype=np.int64), nc, comp_arcs[:, 0]])
    cols = np.concatenate([pc, np.full(len(nc), snk, dtype=np.int64), comp_arcs[:, 1]])
    caps = np.concatenate([v_cert[pc], -v_cert[nc], np.full(len(comp_arcs), big_c, dtype=np.int64)])
    gc = sparse.csr_matrix((caps, (rows, cols)), shape=(n + 2, n + 2), dtype=np.int64)
    gc.sum_duplicates()
    np.minimum(gc.data, big_c, out=gc.data)
    flow_val = int(maximum_flow(gc, src, snk, method=scipy_method).flow_value)
    return "certified" if flow_val == cut_c else None


def _run_scipy_csr(v: np.ndarray, arcs: np.ndarray, big_cap: int, scipy_method: str) -> np.ndarray:
    n = len(v)
    pos = np.flatnonzero(v > 0)
    if not len(pos):
        return np.zeros(n, dtype=bool)
    neg = np.flatnonzero(v < 0)
    src, snk = n, n + 1
    rows = np.concatenate([np.full(len(pos), src, dtype=np.int64), neg, arcs[:, 0]])
    cols = np.concatenate([pos, np.full(len(neg), snk, dtype=np.int64), arcs[:, 1]])
    caps = np.concatenate([v[pos], -v[neg], np.full(len(arcs), big_cap, dtype=np.int64)])

    graph = sparse.csr_matrix((caps, (rows, cols)), shape=(n + 2, n + 2), dtype=np.int64)
    graph.sum_duplicates()
    np.minimum(graph.data, big_cap, out=graph.data)
    result = maximum_flow(graph, src, snk, method=scipy_method)
    residual = (graph - result.flow) > 0
    reachable = breadth_first_order(residual, src, directed=True, return_predecessors=False)

    in_pit = np.zeros(n, dtype=bool)
    in_pit[reachable[reachable < n]] = True
    return in_pit


def _solve_component_scipy(
    comp_vals: np.ndarray,
    comp_arcs: np.ndarray,
    comp_total: float,
    scipy_method: str,
) -> tuple[np.ndarray, str]:
    """Solve one connected component on SciPy CSR and accept only a proven optimal cut."""
    scale = _power_of_two_scale(comp_total, len(comp_vals))
    if scale is not None:
        scaled = comp_vals * scale
        v = np.round(scaled).astype(np.int64)
        big_cap = int(np.abs(v).sum()) + 1
        if big_cap < _MAX_SCIPY_CAP:
            in_pit_c = _run_scipy_csr(v, comp_arcs, big_cap, scipy_method)
            status = _certify_scipy_cut(comp_vals, comp_arcs, in_pit_c, scaled, v, scipy_method)
            if status is not None:
                return in_pit_c, status
    check_solver_memory(len(comp_vals), len(comp_arcs), method="preflow_push")
    return _solve_networkx(comp_vals, comp_arcs, comp_total), "fallback"


def _solve_scipy(values: np.ndarray, arcs: np.ndarray, total: float, scipy_method: str) -> np.ndarray:
    """Solve max-closure with isolated-node pre-pass and exact optimality certificates per component."""
    global _LAST_SOLVE_STATS
    _ = total
    n = len(values)
    in_pit = np.zeros(n, dtype=bool)
    # Strip vacuous self-loops so isolated-node handling matches connected_components counts.
    if len(arcs):
        arcs = arcs[arcs[:, 0] != arcs[:, 1]]
    if len(arcs) == 0:
        _LAST_SOLVE_STATS = {"components": 0, "exact": 0, "certified": 0, "fallbacks": 0}
        return values > 0.0

    # Resolve all isolated nodes exactly by sign before any integer scaling.
    has_arc = np.zeros(n, dtype=bool)
    has_arc[arcs[:, 0]] = True
    has_arc[arcs[:, 1]] = True
    isolated = ~has_arc
    if isolated.any():
        in_pit[isolated] = values[isolated] > 0.0
    if not has_arc.any():
        _LAST_SOLVE_STATS = {"components": 0, "exact": 0, "certified": 0, "fallbacks": 0}
        return in_pit

    adj = sparse.csr_matrix(
        (np.ones(len(arcs), dtype=np.int8), (arcs[:, 0], arcs[:, 1])),
        shape=(n, n),
    )
    n_comp, labels = connected_components(adj, directed=False, return_labels=True)
    counts = np.bincount(labels, minlength=n_comp)
    multi_comps = np.flatnonzero(counts > 1)
    if not len(multi_comps):
        _LAST_SOLVE_STATS = {"components": 0, "exact": 0, "certified": 0, "fallbacks": 0}
        return in_pit

    # Fast path: single active component avoids O(M log M) arc sorting and index remapping.
    if len(multi_comps) == 1 and not isolated.any():
        comp_total = float(np.abs(values).sum())
        in_pit_c, status = _solve_component_scipy(values, arcs, comp_total, scipy_method)
        _LAST_SOLVE_STATS = {
            "components": 1,
            "exact": int(status == "exact"),
            "certified": int(status == "certified"),
            "fallbacks": int(status == "fallback"),
        }
        return in_pit_c

    arc_comp = labels[arcs[:, 0]]
    arc_order = np.argsort(arc_comp, kind="mergesort")
    sorted_arc_comp = arc_comp[arc_order]
    arc_splits = np.searchsorted(sorted_arc_comp, multi_comps)
    arc_ends = np.searchsorted(sorted_arc_comp, multi_comps, side="right")

    node_order = np.argsort(labels, kind="mergesort")
    sorted_labels = labels[node_order]
    node_splits = np.searchsorted(sorted_labels, multi_comps)
    node_ends = np.searchsorted(sorted_labels, multi_comps, side="right")

    stats = {"components": 0, "exact": 0, "certified": 0, "fallbacks": 0}
    local_idx = np.empty(n, dtype=np.int64)
    for ns, ne, as_, ae in zip(node_splits, node_ends, arc_splits, arc_ends):
        comp_nodes = node_order[ns:ne]
        comp_vals = values[comp_nodes]
        if not np.any(comp_vals > 0.0):
            continue
        stats["components"] += 1
        comp_total = float(np.abs(comp_vals).sum())
        local_idx[comp_nodes] = np.arange(len(comp_nodes), dtype=np.int64)
        comp_arcs_global = arcs[arc_order[as_:ae]]
        comp_arcs = np.column_stack([local_idx[comp_arcs_global[:, 0]], local_idx[comp_arcs_global[:, 1]]])

        in_pit_c, status = _solve_component_scipy(comp_vals, comp_arcs, comp_total, scipy_method)
        in_pit[comp_nodes] = in_pit_c
        if status == "exact":
            stats["exact"] += 1
        elif status == "certified":
            stats["certified"] += 1
        else:
            stats["fallbacks"] += 1
    _LAST_SOLVE_STATS = stats
    return in_pit


def _solve_networkx(values: np.ndarray, arcs: np.ndarray, total: float) -> np.ndarray:
    """Solve max-closure using NetworkX preflow-push."""
    big_cap = total + max(1.0, total * 1e-12)
    graph = nx.DiGraph()
    graph.add_nodes_from([SOURCE, SINK])
    graph.add_nodes_from(range(len(values)))
    graph.add_edges_from((SOURCE, int(i), {"cap": float(values[i])}) for i in np.flatnonzero(values > 0))
    graph.add_edges_from((int(i), SINK, {"cap": float(-values[i])}) for i in np.flatnonzero(values < 0))
    graph.add_edges_from((int(b), int(p), {"cap": big_cap}) for b, p in arcs)
    _, (source_side, _) = nx.minimum_cut(graph, SOURCE, SINK, capacity="cap", flow_func=preflow_push)
    in_pit = np.zeros(len(values), dtype=bool)
    for node in source_side:
        if isinstance(node, (int, np.integer)):
            in_pit[node] = True
    return in_pit


def solve_max_closure(values: np.ndarray, arcs: np.ndarray, method: str = DEFAULT_SOLVER_METHOD) -> np.ndarray:
    """Return the maximum-value closed set, up to floating-point tolerance.

    Ties may select different blocks with the same total value. Empty,
    all-positive, all-negative and zero-valued inputs are supported.
    `method` selects the max-flow backend: `'scipy_dinic'` (default),
    `'edmonds_karp'`, or `'preflow_push'`.
    """
    global _LAST_SOLVE_STATS
    if method not in _VALID_METHODS:
        raise ValueError(f"unknown solver method {method!r}; expected one of {_VALID_METHODS}")
    values = np.asarray(values, dtype=float)
    arcs = np.asarray(arcs, dtype=np.int64).reshape(-1, 2)
    if values.ndim != 1 or not np.isfinite(values).all():
        raise ValueError("block values must be a finite one-dimensional array")
    if arcs.size and (arcs.min() < 0 or arcs.max() >= len(values)):
        raise ValueError("precedence indices must refer to existing blocks")
    if not len(values):
        _LAST_SOLVE_STATS = {"components": 0, "exact": 0, "certified": 0, "fallbacks": 0}
        return np.zeros(0, dtype=bool)
    total = float(np.abs(values).sum())
    if not np.isfinite(total):
        raise ValueError("total block value exceeds floating-point range")
    if total == 0.0 or not np.any(values > 0):
        _LAST_SOLVE_STATS = {"components": 0, "exact": 0, "certified": 0, "fallbacks": 0}
        return np.zeros(len(values), dtype=bool)
    if method == "preflow_push":
        _LAST_SOLVE_STATS = {"components": 1, "exact": 0, "certified": 0, "fallbacks": 1}
        return _solve_networkx(values, arcs, total)
    scipy_method = "dinic" if method == "scipy_dinic" else "edmonds_karp"
    return _solve_scipy(values, arcs, total, scipy_method)
