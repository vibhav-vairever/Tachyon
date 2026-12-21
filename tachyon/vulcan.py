"""Vulcan optimises checked Tachyon trees without changing which operations trap."""

import operator

from .frontend import MAX, MIN, Node, Token, integer_value


_OPS = {
    "+": operator.add, "-": operator.sub, "*": operator.mul,
    "==": operator.eq, "!=": operator.ne, "<": operator.lt,
    "<=": operator.le, ">": operator.gt, ">=": operator.ge,
}


def _literal(token, value):
    kind = "boolean" if isinstance(value, bool) else "integer"
    return Node(kind, Token(str(int(value)), token.line, token.column))


def _binary(token, left, right):
    op = token.text
    a = int(left.token.text) if left.kind == "integer" else None
    b = int(right.token.text) if right.kind == "integer" else None
    if a is not None and b is not None:
        if op in ("/", "%"):
            if b == 0:
                return Node("binary", token, (left, right))
            # Python // rounds down. Tachyon truncates toward zero.
            quotient = abs(a) // abs(b)
            if (a < 0) != (b < 0):
                quotient = -quotient
            value = quotient if op == "/" else a - quotient * b
        else:
            value = _OPS[op](a, b)
        if MIN <= value <= MAX:
            return _literal(token, value)

    # Never discard a nonconstant operand, even in 0 * expr or expr % 1.
    if (op in ("+", "-") and b == 0) or (op in ("*", "/") and b == 1):
        return left
    if (op == "+" and a == 0) or (op == "*" and a == 1):
        return right
    return Node("binary", token, (left, right))


def _fold(node, constants):
    kind, token, args = node.kind, node.token, node.args
    if kind == "integer":
        return _literal(token, integer_value(token))
    if kind == "minimum":
        return _literal(token, MIN)
    if kind == "variable":
        return constants.get(token.text, node)
    if kind == "block":
        local = constants.copy()
        bindings = []
        for binding in args[:-1]:
            value = _fold(binding.args[0], local)
            if value.kind in ("integer", "boolean"):
                local[binding.token.text] = value
            else:
                # let evaluates eagerly, even if no one reads this variable.
                bindings.append(Node("let", binding.token, (value,)))
        result = _fold(args[-1], local)
        return Node("block", token, (*bindings, result)) if bindings else result
    if kind == "if":
        test = _fold(args[0], constants)
        if test.kind == "boolean":
            return _fold(args[1] if test.token.text == "1" else args[2], constants)
        return Node(kind, token, (test, _fold(args[1], constants), _fold(args[2], constants)))
    if kind == "negate":
        value = _fold(args[0], constants)
        if value.kind == "integer" and int(value.token.text) != MIN:
            return _literal(token, -int(value.token.text))
        return Node(kind, token, (value,))
    if kind == "binary":
        return _binary(token, _fold(args[0], constants), _fold(args[1], constants))
    if kind == "call":
        return Node(kind, token, tuple(_fold(arg, constants) for arg in args))
    if kind == "boolean":
        return node
    raise AssertionError(kind)


def optimise(functions):
    """Follow calls after folding, preserving source order even for recursive groups."""
    pending = ["main"]
    live = {}
    while pending:
        key = pending.pop()
        if key in live:
            continue
        name, params, body = functions[key]
        body = _fold(body, {})
        live[key] = (name, params, body)
        stack = [body]
        while stack:
            node = stack.pop()
            if node.kind == "call":
                pending.append(node.token.text)
            stack.extend(node.args)
    return {key: live[key] for key in functions if key in live}
