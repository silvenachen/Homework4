from .dependency_graph import (
    DependencyGraphNode,
    DependencyGraphEdge,
    construct_dependency_graph,
    collect_loop_metadata,
)
from .normalize import normalize
from collections.abc import Callable
from .. import nodes as smpl


def collect_loop_levels(loop_root: smpl.ForLoop) -> list[smpl.Index]:
    """
    Recursively collects indexes of all loops. To simplify the implementation
    we assume that all loops are nested within each other.
    """
    loop_lvls = [loop_root.lvl]

    for stmt in loop_root.body.bodies:
        if isinstance(stmt, smpl.ForLoop):
            loop_lvls.extend(collect_loop_levels(stmt))

    return loop_lvls


# def advanced_vectorization(
#     dependency_graph: dict[DependencyGraphNode, set[DependencyGraphEdge]],
#     loop_lvls: list[smpl.Index],
#     loop_metadata: dict[smpl.Index, tuple[int, int, int]],
# ) -> list[smpl.SimpleLangNode]:
#     """
#     TODO: Recursively vectorize loops using the advanced vectorization algorithm by deciding
#     which statements can be parallelized based on the dependency graph.

#     Args:
#         dependency_graph: Data dependencies between operations
#         loop_lvls: Loop levels to process from outermost to innermost
#         loop_metadata: Loop bounds and step for each level

#     Returns:
#         List of vectorized statements and sequential loops
#     """
#     pass

import operator
from .dependency_graph import (
    DependencyGraphNode,
    DependencyGraphEdge,
    construct_dependency_graph,
    collect_loop_metadata,
)
from .normalize import normalize
from collections.abc import Callable
from .. import nodes as smpl


def collect_loop_levels(loop_root: smpl.ForLoop) -> list[smpl.Index]:
    loop_lvls = [loop_root.lvl]
    for stmt in loop_root.body.bodies:
        if isinstance(stmt, smpl.ForLoop):
            loop_lvls.extend(collect_loop_levels(stmt))
    return loop_lvls


def _find_sccs(
    dependency_graph: dict[DependencyGraphNode, set[DependencyGraphEdge]]
) -> list[set[DependencyGraphNode]]:
    index_counter = [0]
    stack = []
    lowlink = {}
    index = {}
    on_stack = {}
    sccs = []

    def strongconnect(node):
        index[node] = index_counter[0]
        lowlink[node] = index_counter[0]
        index_counter[0] += 1
        stack.append(node)
        on_stack[node] = True

        for edge in dependency_graph.get(node, set()):
            neighbor = edge.target
            if neighbor not in index:
                strongconnect(neighbor)
                lowlink[node] = min(lowlink[node], lowlink[neighbor])
            elif on_stack.get(neighbor, False):
                lowlink[node] = min(lowlink[node], index[neighbor])

        if lowlink[node] == index[node]:
            scc = set()
            while True:
                w = stack.pop()
                on_stack[w] = False
                scc.add(w)
                if w == node:
                    break
            sccs.append(scc)

    for node in dependency_graph:
        if node not in index:
            strongconnect(node)

    return sccs


def _topological_order(
    sccs: list[set[DependencyGraphNode]],
    dependency_graph: dict[DependencyGraphNode, set[DependencyGraphEdge]],
) -> list[set[DependencyGraphNode]]:
    node_to_scc = {}
    for i, scc in enumerate(sccs):
        for node in scc:
            node_to_scc[node] = i

    scc_deps = {i: set() for i in range(len(sccs))}
    for node in dependency_graph:
        for edge in dependency_graph[node]:
            src_scc = node_to_scc[node]
            tgt_scc = node_to_scc[edge.target]
            if src_scc != tgt_scc:
                scc_deps[src_scc].add(tgt_scc)

    in_degree = {i: 0 for i in range(len(sccs))}
    for i in scc_deps:
        for j in scc_deps[i]:
            in_degree[j] += 1

    queue = [i for i in range(len(sccs)) if in_degree[i] == 0]
    order = []
    while queue:
        node = queue.pop(0)
        order.append(node)
        for neighbor in scc_deps[node]:
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)

    return [sccs[i] for i in order]


def _vectorize_idx(expr, lvl, start, end, stride):
    from .dependency_testing import extract_coeff
    coeff, const = extract_coeff(expr, lvl)
    if coeff != 0:
        new_start  = start  * coeff + const
        new_end    = end    * coeff + const
        new_stride = stride * coeff
        return smpl.VectorIndex(new_start, new_end, new_stride)
    return expr


def _vectorize_expr(expr, lvl, start, end, stride):
    match expr:
        case smpl.Load(buffer, indices):
            new_indices = tuple(_vectorize_idx(idx, lvl, start, end, stride) for idx in indices)
            return smpl.Load(buffer, new_indices)
        case smpl.Call(op, args):
            new_args = tuple(_vectorize_expr(arg, lvl, start, end, stride) for arg in args)
            return smpl.Call(op, new_args)
        case _:
            return expr


def _vectorize_store(store, lvl, start, end, stride):
    new_indices = tuple(_vectorize_idx(idx, lvl, start, end, stride) for idx in store.indices)
    new_value   = _vectorize_expr(store.value, lvl, start, end, stride)
    return smpl.Store(store.buffer, new_indices, new_value)


def advanced_vectorization(
    dependency_graph: dict[DependencyGraphNode, set[DependencyGraphEdge]],
    loop_lvls: list[smpl.Index],
    loop_metadata: dict[smpl.Index, tuple[int, int, int]],
) -> list[smpl.SimpleLangNode]:

    if not loop_lvls:
        # no more loop levels, return statements in original order
        return [node.stmt for node in dependency_graph]

    current_lvl = loop_lvls[0]
    start, end, stride = loop_metadata[current_lvl]
    start  = start.val  if isinstance(start,  smpl.Literal) else start
    end    = end.val    if isinstance(end,    smpl.Literal) else end
    stride = stride.val if isinstance(stride, smpl.Literal) else stride

    sccs = _find_sccs(dependency_graph)

    result = []
    for scc in _topological_order(sccs, dependency_graph):
        has_cycle = (
            len(scc) > 1 or
            any(
                edge.target in scc and edge.loop_lvl == current_lvl
                for node in scc
                for edge in dependency_graph[node]
            )
        )

        if not has_cycle:
            for node in scc:
                result.append(_vectorize_store(node.stmt, current_lvl, start, end, stride))
        else:
            # preserve original statement order when building subgraph
            sub_graph = {
                node: dependency_graph[node]
                for node in dependency_graph
                if node in scc
            }
            inner_result = advanced_vectorization(
                sub_graph,
                loop_lvls[1:],
                loop_metadata,
            )
            result.append(smpl.ForLoop(
                current_lvl,
                smpl.Literal(start),
                smpl.Literal(end),
                smpl.Literal(stride),
                smpl.Block(tuple(inner_result)),
            ))

    return result


def vectorize(
    simple_lang_ir: smpl.Function,
    dependency_test: Callable[
        [DependencyGraphNode, DependencyGraphNode],
        tuple[DependencyGraphNode, DependencyGraphEdge] | None,
    ],
) -> smpl.Function:
    vectorized_prgm = []

    for stmt in simple_lang_ir.body.bodies:
        if isinstance(stmt, smpl.ForLoop):
            normalized_stmt = normalize(stmt)
            dependency_graph = construct_dependency_graph(
                normalized_stmt, dependency_test
            )
            loop_lvls = collect_loop_levels(normalized_stmt)
            loop_metadata = collect_loop_metadata(normalized_stmt)
            vectorized_loop = advanced_vectorization(
                dependency_graph, loop_lvls, loop_metadata
            )
            vectorized_prgm.extend(vectorized_loop)
        else:
            vectorized_prgm.append(stmt)

    return smpl.Function(
        simple_lang_ir.name, simple_lang_ir.args, smpl.Block(tuple(vectorized_prgm))
    )


def vectorize(
    simple_lang_ir: smpl.Function,
    dependency_test: Callable[
        [DependencyGraphNode, DependencyGraphNode],
        tuple[DependencyGraphNode, DependencyGraphEdge] | None,
    ],
) -> smpl.Function:
    """
    Vectorize loops in a SimpleLang function using SCC-based dependency analysis.

    For each ForLoop, constructs a dependency graph, collects loop metadata, and applies
    advanced vectorization to transform independent iterations into vector operations.

    Args:
        simple_lang_ir: Function IR containing ForLoop constructs to vectorize
        dependency_test: Callable that checks for data dependencies between statements

    Returns:
        New Function with vectorized loops and preserved non-loop statements
    """
    vectorized_prgm = []

    for stmt in simple_lang_ir.body.bodies:
        if isinstance(stmt, smpl.ForLoop):
            normalized_stmt = normalize(stmt)
            print("normalized_stmt")
            print(repr(normalized_stmt))
            print(repr(normalized_stmt.body.bodies[0]))
            # construct the dependency graph and perform dependency testing
            dependency_graph = construct_dependency_graph(
                normalized_stmt, dependency_test
            )
            loop_lvls = collect_loop_levels(normalized_stmt)
            loop_metadata = collect_loop_metadata(normalized_stmt)
            vectorized_loop = advanced_vectorization(
                dependency_graph, loop_lvls, loop_metadata
            )
            vectorized_prgm.extend(vectorized_loop)
        else:
            vectorized_prgm.append(stmt)

    return smpl.Function(
        simple_lang_ir.name, simple_lang_ir.args, smpl.Block(tuple(vectorized_prgm))
    )
