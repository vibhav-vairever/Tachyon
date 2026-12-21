"""Parser and static checks shared by the development and production builds."""

from dataclasses import dataclass
import re


class CompileError(Exception):
    pass


@dataclass(frozen=True)
class Token:
    text: str
    line: int
    column: int

    def error(self, message):
        raise CompileError(f"{self.line}:{self.column}: {message}")


@dataclass(frozen=True)
class Node:
    kind: str
    token: Token
    args: tuple = ()


PATTERN = re.compile(r"\s+|//[^\n]*|[A-Za-z_]\w*|[0-9]+|\|>|==|!=|>=|<=|.", re.ASCII)
PREC = {"|>": 1, "==": 2, "!=": 2, "<": 2, "<=": 2, ">": 2, ">=": 2,
        "+": 3, "-": 3, "*": 4, "/": 4, "%": 4}


def lex(source):
    line, col = 1, 1
    for match in PATTERN.finditer(source):
        word = match.group()
        if not word.isspace() and not word.startswith("//"):
            yield Token(word, line, col)
        if "\n" in word:
            line += word.count("\n")
            col = len(word.rsplit("\n", 1)[1]) + 1
        else:
            col += len(word)
    yield Token("<end>", line, col)


class Parser:
    def __init__(self, source):
        self.tokens = iter(lex(source))
        self.here = next(self.tokens)

    def take(self, expected=None):
        tok = self.here
        if expected is not None and tok.text != expected:
            tok.error(f"expected {expected!r}, found {tok.text!r}")
        if tok.text == "<end>":
            tok.error("unexpected end of file")
        self.here = next(self.tokens)
        return tok

    def name(self):
        tok = self.take()
        if not tok.text.isascii() or not tok.text.isidentifier() or tok.text in ("if", "else", "let"):
            tok.error(f"expected a name, found {tok.text!r}")
        return tok

    def arguments(self, read):
        self.take("(")
        items = []
        if self.here.text != ")":
            items.append(read())
            while self.here.text == ",":
                self.take()
                items.append(read())
        self.take(")")
        return tuple(items)

    def program(self):
        functions = {}
        while self.here.text != "<end>":
            name = self.name()
            if name.text in functions:
                name.error(f"duplicate function '{name.text}'")
            params = self.arguments(self.name)
            functions[name.text] = (name, params, self.block())
        if "main" not in functions:
            self.here.error("add a main() function")
        if functions["main"][1]:
            functions["main"][0].error("main() takes no arguments")
        return functions

    def block(self):
        opening = self.take("{")
        bindings = []
        while self.here.text == "let":
            self.take()
            var = self.name()
            self.take("=")
            bindings.append(Node("let", var, (self.expr(),)))
            if self.here.text == ";":
                self.take()
        result = self.expr()
        self.take("}")
        return Node("block", opening, (*bindings, result))

    def expr(self, minimum=1):
        tok = self.here
        if tok.text == "if":
            self.take()
            cond = self.expr()
            yes = self.block()
            self.take("else")
            left = Node("if", tok, (cond, yes, self.block()))
        elif tok.text == "(":
            self.take()
            left = self.expr()
            self.take(")")
        elif tok.text == "-":
            self.take()
            if self.here.text == "9223372036854775808":
                self.take()
                left = Node("minimum", tok)
            else:
                left = Node("negate", tok, (self.expr(5),))
        elif tok.text.isascii() and tok.text.isdecimal():
            left = Node("integer", self.take())
        else:
            name = self.name()
            if self.here.text == "(":
                left = Node("call", name, self.arguments(self.expr))
            else:
                left = Node("variable", name)
        while PREC.get(self.here.text, 0) >= minimum:
            op = self.take()
            if op.text == "|>":
                left = Node("call", self.name(), (left,))
            else:
                right = self.expr(PREC[op.text] + 1)
                left = Node("binary", op, (left, right))
        return left


MIN = -(1 << 63)
MAX = (1 << 63) - 1
COMPARISONS = {"<", ">", "==", "!=", "<=", ">="}


def integer_value(tok):
    digits = tok.text.lstrip("-").lstrip("0") or "0"
    if len(digits) > 19:
        tok.error("integer exceeds the signed 64-bit range")
    value = int(digits) * (-1 if tok.text.startswith("-") else 1)
    if not MIN <= value <= MAX:
        tok.error("integer exceeds the signed 64-bit range")
    return value


def check(functions):
    """Reject invalid code in every branch, even when Vulcan could remove it."""
    def expect(node, names, expected="integer"):
        actual = infer(node, names)
        if actual != expected:
            node.token.error(f"expected {expected}, got {actual}")

    def infer(node, names):
        kind, tok, args = node.kind, node.token, node.args
        if kind == "integer":
            integer_value(tok)
            return "integer"
        if kind in ("minimum", "boolean"):
            return "integer" if kind == "minimum" else "boolean"
        if kind == "block":
            local = names.copy()
            for binding in args[:-1]:
                key = binding.token.text
                if key in local:
                    binding.token.error(f"'{key}' is already defined in this scope")
                local[key] = infer(binding.args[0], local)
            return infer(args[-1], local)
        if kind == "variable":
            if tok.text not in names:
                tok.error(f"unknown variable '{tok.text}'")
            return names[tok.text]
        if kind == "if":
            expect(args[0], names, "boolean")
            branch = infer(args[1], names)
            expect(args[2], names, branch)
            return branch
        if kind == "call":
            if tok.text not in functions:
                tok.error(f"unknown function '{tok.text}'")
            count = len(functions[tok.text][1])
            if len(args) != count:
                tok.error(f"'{tok.text}' expects {count} arguments, got {len(args)}")
        elif kind not in ("binary", "negate"):
            tok.error(f"invalid expression '{kind}'")
        for arg in args:
            expect(arg, names)
        return "boolean" if kind == "binary" and tok.text in COMPARISONS else "integer"

    for name, params, body in functions.values():
        if len(params) > 8:
            name.error("this backend currently supports at most eight parameters")
        env = {}
        for p in params:
            if p.text in env:
                p.error(f"duplicate parameter '{p.text}'")
            env[p.text] = "integer"
        expect(body, env)
