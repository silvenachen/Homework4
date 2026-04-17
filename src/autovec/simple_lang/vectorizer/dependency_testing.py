from .dependency_graph import DependencyGraphNode, DependencyGraphEdge
from .. import nodes as smpl
import operator

def extract_coeff(expr, lvl: smpl.Index) -> tuple[int, int]:
    """extract the coefficient and constant of the expression"""
    match expr:
        case smpl.Index(name) if name == lvl.name:
            return (1, 0)
        case smpl.Literal(val):
            return (0, val)
        case smpl.Call(smpl.Literal(op), (left, right)) if op == operator.add:
            lc, lk = extract_coeff(left, lvl)
            rc, rk = extract_coeff(right, lvl)
            return (lc + rc, lk + rk)
        case smpl.Call(smpl.Literal(op), (left, right)) if op == operator.sub:
            lc, lk = extract_coeff(left, lvl)
            rc, rk = extract_coeff(right, lvl)
            return (lc - rc, lk - rk)
        case smpl.Call(smpl.Literal(op), (left, right)) if op == operator.mul:
            lc, lk = extract_coeff(left, lvl)
            rc, rk = extract_coeff(right, lvl)
            if lc == 0:
                return (rc * lk, rk * lk)
            else:
                return (lc * rk, lk * rk)
        case _:
            return (0, 0)
        
def test_single_dimension(
    write_idx,
    read_idx,
    lvl,
    loop_range,
    allow_zero_distance: bool = True,
) -> bool:
    start, end, stride = loop_range
    start = start.val if isinstance(start, smpl.Literal) else start
    end = end.val if isinstance(end, smpl.Literal) else end
    stride = stride.val if isinstance(stride, smpl.Literal) else stride
    N = (end - start) // stride

    wc, wk = extract_coeff(write_idx, lvl)
    rc, rk = extract_coeff(read_idx,  lvl)

    # ZIV test
    if wc == 0 and rc == 0:
        return wk == rk
    # Strong SIV test
    if wc == rc and wc != 0:
        distance = wk - rk
        if allow_zero_distance:
            return 0 < distance < N or distance == 0
        else:
            return 0 < distance < N    # WAW exclude distance=0

    # Weak Zero SIV
    if wc == 0 and rc != 0:
        if (wk - rk) % rc != 0:
            return False
        i_val = (wk - rk) // rc
        return 0 <= i_val < N
    if rc == 0 and wc != 0:
        if (rk - wk) % wc != 0:
            return False
        i_val = (rk - wk) // wc
        return 0 <= i_val < N

    return True


def indices_dependent(
    indices1,
    indices2,
    loop_metadata,
    allow_zero_distance: bool = True,
) -> smpl.Index | None:
    for lvl, loop_range in loop_metadata.items():
        all_dims = True
        for w_idx, r_idx in zip(indices1, indices2):
            if not test_single_dimension(w_idx, r_idx, lvl, loop_range, allow_zero_distance):
                all_dims = False
                break
        if all_dims:
            return lvl
    return None


def collect_loads(node, buffer):
    """
    Recursively collect all indices of Load statements that access the given buffer.
    """
    result = []
    match node:
        case smpl.Load(buf, indices) if buf == buffer:
            result.append(indices)
        case smpl.Call(_, args):
            for arg in args:
                result.extend(collect_loads(arg, buffer))
    return result


def dependency_test(
    stmt1: DependencyGraphNode,
    stmt2: DependencyGraphNode,
    loop_metadata: dict[smpl.Index, tuple[int, int, int]],
) -> tuple[DependencyGraphEdge, ...]:
    """
    TODO: Perform dependency analysis between stmt1 and stmt2.

    This function should implement dependency testing for Flow, Anti and Output dependencies.
    Implement tests for ZIV, Strong SIV and Weak Zero SIV.

    Args:
        stmt1: Statement 1
        stmt2: Statement 2
        loop_lvls: Loop levels ordered from outermost to innermost
        loop_metadata: Dictionary mapping loop indices to their (start, end, stride)
                      bounds. Can be used to determine if dependencies exist within loop ranges.

    Returns:
        A tuple of DependencyGraphEdge objects representing all detected dependencies
        between the two statements. Empty tuple if no dependencies exist.
    """
    #pass
    store1 = stmt1.stmt
    store2 = stmt2.stmt
    edges = []

    # Flow dependency
    reads2 = collect_loads(store2.value, store1.buffer)
    for r_idx in reads2:
        lvl = indices_dependent(store1.indices, r_idx, loop_metadata, allow_zero_distance=True)
        if lvl is not None:
            edges.append(DependencyGraphEdge(lvl, stmt1, stmt2))
            break
    # Anti dependency
    reads1 = collect_loads(store1.value, store2.buffer)
    for r_idx in reads1:
        lvl = indices_dependent(r_idx, store2.indices, loop_metadata, allow_zero_distance=False)
        if lvl is not None:
            edges.append(DependencyGraphEdge(lvl, stmt1, stmt2))
            break

    #Output dependency (WAW)
    if store1.buffer == store2.buffer and stmt1 != stmt2:
        lvl = indices_dependent(store1.indices, store2.indices, loop_metadata, allow_zero_distance=False)
        if lvl is not None:
            edges.append(DependencyGraphEdge(lvl, stmt1, stmt2))
    return tuple(edges)