"""Lower a checked function to a relocatable section of AArch64 instructions.

Integer arguments arrive in x0..x7. Expressions return in x0. Stack slots hold
values live across calls. x9..x12 are scratch, x18 is reserved by Apple, x28
is the stack floor, and x29/x30 form the frame record. SP stays 16-byte aligned.
"""

from .arm64 import Assembler
from .frontend import COMPARISONS, MIN, integer_value


_COND = {"==": "eq", "!=": "ne", ">": "gt", "<": "lt", "<=": "le", ">=": "ge"}
SP, FP, LR, ZR = 31, 29, 30, 31


def slots(node):
    """High-water mark of simultaneously live locals and intermediate results."""
    kind, args = node.kind, node.args
    if kind == "block":
        return max(i + slots(v) for i, v in enumerate(args))
    if kind == "binary":
        return max(slots(args[0]), 1 + slots(args[1]))
    if kind == "call":
        return max([len(args)] + [i + slots(arg) for i, arg in enumerate(args)])
    return max(map(slots, args), default=0)


class Function:
    def __init__(self, name):
        self.name = name
        self.a = Assembler()
        self.serial = 0
        self.loop = self.fresh()

    def fresh(self):
        self.serial += 1
        return f".{self.name}.{self.serial}"

    def lower(self, params, body):
        a = self.a
        frame = (8 * (len(params) + slots(body)) + 15) & ~15
        if frame > 4080:
            body.token.error("too many live values for one stack frame")
        a.label("fn_" + self.name)
        # Check the proposed stack pointer before writing to the new frame.
        a.sub_imm(9, SP, frame)
        a.sub_imm(9, 9, 16)
        a.cmp(9, 28)
        a.b_cond("lo", "err_stack")
        a.stp_pre(FP, LR, SP, -16)
        a.add_imm(FP, SP, 0)
        if frame:
            a.sub_imm(SP, SP, frame)
        a.label(self.loop)
        env = {}
        for i, param in enumerate(params):
            a.str(i, SP, 8 * i)
            env[param.text] = i
        self.expr(body, env, len(params), tail=True)
        if frame:
            a.add_imm(SP, SP, frame)
        a.ldp_post(FP, LR, SP, 16)
        a.ret()
        return a

    def expr(self, node, env, free, tail=False):
        a = self.a
        kind, tok, args = node.kind, node.token, node.args
        if kind in ("integer", "boolean", "minimum"):
            a.mov_imm(0, MIN if kind == "minimum" else integer_value(tok))
        elif kind == "variable":
            a.ldr(0, SP, 8 * env[tok.text])
        elif kind == "block":
            local = env.copy()
            for binding in args[:-1]:
                self.expr(binding.args[0], local, free)
                a.str(0, SP, 8 * free)
                local[binding.token.text] = free
                free += 1
            self.expr(args[-1], local, free, tail)
        elif kind == "negate":
            self.expr(args[0], env, free)
            a.subs(0, ZR, 0)
            a.b_cond("vs", "err_overflow")
        elif kind == "if":
            yes, done = self.fresh(), self.fresh()
            cond = args[0]
            if cond.kind == "binary" and cond.token.text in COMPARISONS:
                self.operands(cond.args, env, free)
                a.cmp(9, 0)
                a.b_cond(_COND[cond.token.text], yes)
            else:
                self.expr(cond, env, free)
                a.cmp(0, ZR)
                a.b_cond("ne", yes)
            self.expr(args[2], env, free, tail)
            a.b(done)
            a.label(yes)
            self.expr(args[1], env, free, tail)
            a.label(done)
        elif kind == "binary":
            self.operands(args, env, free)
            self.binary(tok.text)
        elif kind == "call":
            # Stage evaluated arguments so nested calls cannot clobber earlier
            # values. For tail recursion, rebind them together in the same frame.
            for i, arg in enumerate(args):
                self.expr(arg, env, free + i)
                a.str(0, SP, 8 * (free + i))
            for i in range(len(args)):
                a.ldr(i, SP, 8 * (free + i))
            if tail and tok.text == self.name:
                a.b(self.loop)
            else:
                a.bl("fn_" + tok.text)
        else:
            raise AssertionError(kind)

    def operands(self, args, env, free):
        self.expr(args[0], env, free)
        self.a.str(0, SP, 8 * free)
        self.expr(args[1], env, free + 1)
        self.a.ldr(9, SP, 8 * free)

    def binary(self, op):
        # Operands are x9 (left), x0 (right). The result overwrites x0.
        a = self.a
        if op in ("+", "-"):
            (a.adds if op == "+" else a.subs)(0, 9, 0)
            a.b_cond("vs", "err_overflow")
        elif op == "*":
            # A signed product fits if its top half repeats the low half's sign.
            a.smulh(10, 9, 0)
            a.mul(0, 9, 0)
            a.asr(11, 0, 63)
            a.cmp(10, 11)
            a.b_cond("ne", "err_overflow")
        elif op in ("/", "%"):
            a.cmp(0, ZR)
            a.b_cond("eq", "err_divzero")
            if op == "/":
                # A64 SDIV returns MIN for MIN / -1. Tachyon must trap instead.
                divide = self.fresh()
                a.mov_imm(10, MIN)
                a.cmp(9, 10)
                a.b_cond("ne", divide)
                a.add_imm(10, 0, 1)
                a.cmp(10, ZR)
                a.b_cond("eq", "err_overflow")
                a.label(divide)
                a.sdiv(0, 9, 0)
            else:
                a.sdiv(10, 9, 0)
                a.msub(0, 10, 0, 9)
        else:
            done = self.fresh()
            a.cmp(9, 0)
            a.mov_imm(0, 1)
            a.b_cond(_COND[op], done)
            a.mov_imm(0, 0)
            a.label(done)
