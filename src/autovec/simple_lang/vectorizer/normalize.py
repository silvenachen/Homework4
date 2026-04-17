from .. import nodes as smpl
import operator

def _substitute(node: smpl.SimpleLangNode, lvl: smpl.Index, replacement: smpl.SimpleLangExpression) -> smpl.SimpleLangNode:
    match node:
        case smpl.Index(name) if name == lvl.name:
            return replacement

        case smpl.Index(_):
            return node

        case smpl.Literal(_):
            return node

        case smpl.Variable(_, _):
            return node

        case smpl.Call(op, args):
            new_args = tuple(_substitute(arg, lvl, replacement) for arg in args)
            return smpl.Call(op, new_args)

        case smpl.Load(buffer, indices):
            new_indices = tuple(_substitute(idx, lvl, replacement) for idx in indices)
            return smpl.Load(buffer, new_indices)
        case smpl.Store(buffer, indices, value):
            new_indices = tuple(_substitute(idx, lvl, replacement) for idx in indices)
            new_value = _substitute(value, lvl, replacement)
            return smpl.Store(buffer, new_indices, new_value)

        case smpl.Block(bodies):
            new_bodies = tuple(_substitute(b, lvl, replacement) for b in bodies)
            return smpl.Block(new_bodies)

        case smpl.ForLoop(inner_lvl, start, end, stride, body):
            # replace the start/end/stride and body of the inner loop
            new_start = _substitute(start,lvl, replacement)
            new_end = _substitute(end, lvl, replacement)
            new_stride = _substitute(stride, lvl, replacement)
            new_body = _substitute(body,lvl, replacement)
            return smpl.ForLoop(inner_lvl, new_start, new_end, new_stride, new_body)

        case _:
            return node


def normalize(loop_root: smpl.ForLoop) -> smpl.ForLoop:
    """
    TODO: Perform loop normalization.

    This function should perform recursive rewrite on a loop to normalize the
    loop bounds.

    Args:
        loop_root: The root loop node to normalize.

    Returns:
        A normalized loop node with normalized bounds.
    """
    # pass
    start = loop_root.start.val
    end = loop_root.end.val
    stride = loop_root.stride.val
    lvl = loop_root.lvl #Index name, is a Index class
    new_iter_count = (end - start) // stride
    if start == 0 and stride == 1: 
        # no need to normalize
        replacement = lvl
    else:
        # start + stride * lvl
        replacement = smpl.Call(smpl.Literal(operator.add),(smpl.Literal(start),smpl.Call(smpl.Literal(operator.mul),(smpl.Literal(stride), lvl))))
    new_body = _substitute(loop_root.body, lvl, replacement)
    new_bodies = []
    for stmt in new_body.bodies:
        if isinstance(stmt, smpl.ForLoop):
            new_bodies.append(normalize(stmt))
        else:
            new_bodies.append(stmt)
    new_body = smpl.Block(tuple(new_bodies))
    return smpl.ForLoop(
        lvl,
        smpl.Literal(0),
        smpl.Literal(new_iter_count),
        smpl.Literal(1),
        new_body,
    )

