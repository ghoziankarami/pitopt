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

import networkx as nx
import numpy as np
from networkx.algorithms.flow import preflow_push
from scipy import sparse
from scipy.sparse.csgraph import breadth_first_order, connected_components, maximum_flow

SOURCE, SINK = "__source__", "__sink__"
_TARGET_INT_TOTAL = float(1 << 30)
_MAX_SCIPY_CAP = (1 << 31) - 1
_MIN_SCALED_UNIT = 16.0
DEFAULT_SOLVER_METHOD = "scipy_dinic"
_VALID_METHODS = ("scipy_dinic", "edmonds_karp", "preflow_push")


def _quantization_is_safe(values: np.ndarray, v: np.ndarray, scale: float, big_cap: int) -> bool:
    if big_cap >= _MAX_SCIPY_CAP:
        return False
    nonzero = values != 0.0
    if not nonzero.any():
        return True
    zeroed = nonzero & (v == 0)
    if len(values) <= 2000:
        if np.any(zeroed):
            return False
        min_abs = float(np.abs(values[nonzero]).min())
        return (min_abs * scale) >= _MIN_SCALED_UNIT
    if np.any(zeroed):
        total_abs = float(np.abs(values[nonzero]).sum())
        lost_abs = float(np.abs(values[zeroed]).sum())
        if lost_abs > total_abs * 1e-6:
            return False
    return True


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
    result = maximum_flow(graph, src, snk, method=scipy_method)
    residual = (graph - result.flow) > 0
    reachable = breadth_first_order(residual, src, directed=True, return_predecessors=False)

    in_pit = np.zeros(n, dtype=bool)
    in_pit[reachable[reachable < n]] = True
    return in_pit


def _solve_scipy(values: np.ndarray, arcs: np.ndarray, total: float, scipy_method: str) -> np.ndarray:
    """Solve max-closure using vectorized CSR Dinic/Edmonds-Karp with dynamic-range quantization guard."""
    scale = _TARGET_INT_TOTAL / total
    v = np.round(values * scale).astype(np.int64)
    big_cap = int(np.abs(v).sum()) + 1

    if _quantization_is_safe(values, v, scale, big_cap):
        return _run_scipy_csr(v, arcs, big_cap, scipy_method)

    # Guard triggered: isolate zero-arc blocks in exact float64 and solve each connected component
    # at its own full scale (falling back to float64 preflow_push only on extreme-range components).
    n = len(values)
    if len(arcs) == 0:
        return values > 0.0

    adj = sparse.csr_matrix(
        (np.ones(len(arcs), dtype=np.int8), (arcs[:, 0], arcs[:, 1])),
        shape=(n, n),
    )
    n_comp, labels = connected_components(adj, directed=False, return_labels=True)
    counts = np.bincount(labels, minlength=n_comp)

    in_pit = np.zeros(n, dtype=bool)
    isolated = counts[labels] == 1
    if isolated.any():
        in_pit[isolated] = values[isolated] > 0.0

    multi_comps = np.flatnonzero(counts > 1)
    if not len(multi_comps):
        return in_pit

    # Group nodes and arcs by component in O(N + M)
    arc_comp = labels[arcs[:, 0]]
    arc_order = np.argsort(arc_comp, kind="mergesort")
    sorted_arc_comp = arc_comp[arc_order]
    arc_splits = np.searchsorted(sorted_arc_comp, multi_comps)
    arc_ends = np.searchsorted(sorted_arc_comp, multi_comps, side="right")

    node_order = np.argsort(labels, kind="mergesort")
    sorted_labels = labels[node_order]
    node_splits = np.searchsorted(sorted_labels, multi_comps)
    node_ends = np.searchsorted(sorted_labels, multi_comps, side="right")

    local_idx = np.empty(n, dtype=np.int64)
    for comp_i, ns, ne, as_, ae in zip(multi_comps, node_splits, node_ends, arc_splits, arc_ends):
        comp_nodes = node_order[ns:ne]
        comp_vals = values[comp_nodes]
        if not np.any(comp_vals > 0.0):
            continue
        comp_total = float(np.abs(comp_vals).sum())
        local_idx[comp_nodes] = np.arange(len(comp_nodes), dtype=np.int64)
        comp_arcs_global = arcs[arc_order[as_:ae]]
        comp_arcs = np.column_stack([local_idx[comp_arcs_global[:, 0]], local_idx[comp_arcs_global[:, 1]]])

        comp_scale = _TARGET_INT_TOTAL / comp_total
        v_c = np.round(comp_vals * comp_scale).astype(np.int64)
        big_c = int(np.abs(v_c).sum()) + 1
        if _quantization_is_safe(comp_vals, v_c, comp_scale, big_c):
            in_pit[comp_nodes] = _run_scipy_csr(v_c, comp_arcs, big_c, scipy_method)
        else:
            in_pit[comp_nodes] = _solve_networkx(comp_vals, comp_arcs, comp_total)
        _ = comp_i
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
    if method not in _VALID_METHODS:
        raise ValueError(f"unknown solver method {method!r}; expected one of {_VALID_METHODS}")
    values = np.asarray(values, dtype=float)
    arcs = np.asarray(arcs, dtype=np.int64).reshape(-1, 2)
    if values.ndim != 1 or not np.isfinite(values).all():
        raise ValueError("block values must be a finite one-dimensional array")
    if arcs.size and (arcs.min() < 0 or arcs.max() >= len(values)):
        raise ValueError("precedence indices must refer to existing blocks")
    if not len(values):
        return np.zeros(0, dtype=bool)
    total = float(np.abs(values).sum())
    if not np.isfinite(total):
        raise ValueError("total block value exceeds floating-point range")
    if total == 0.0 or not np.any(values > 0):
        return np.zeros(len(values), dtype=bool)
    if method == "preflow_push":
        return _solve_networkx(values, arcs, total)
    scipy_method = "dinic" if method == "scipy_dinic" else "edmonds_karp"
    return _solve_scipy(values, arcs, total, scipy_method)
