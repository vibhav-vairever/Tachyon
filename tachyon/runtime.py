"""Position-independent Darwin/arm64 entry point, integer output and errors.

The compiler reserves x28 for the stack floor, 512 KiB below entry SP.
These direct Darwin syscalls are a platform-specific bootstrap dependency.
They are not a stable replacement for the public system library ABI.
"""

from .arm64 import Assembler, AssemblyError


STACK_BUDGET = 512 * 1024
_ERRORS = {
    "err_overflow": b"integer overflow\n",
    "err_divzero": b"division by zero\n",
    "err_stack": b"stack limit exceeded\n",
}


def emit_runtime(a: Assembler) -> None:
    if a.pos:
        raise AssemblyError("runtime entry must start at byte zero")
    a.label("entry")
    a.mov_imm(9, STACK_BUDGET)
    a.add_imm(28, 31, 0)  # SP cannot be used as a SUB shifted-register operand.
    a.sub(28, 28, 9)
    a.bl("fn_main")

    # Generate decimal digits backwards into an aligned 32-byte scratch area.
    # Keep x0 for the sign. Unsigned division handles even abs(INT64_MIN).
    a.sub_imm(31, 31, 32)
    a.add_imm(21, 31, 31)
    a.mov_imm(7, 10)
    a.strb(7, 21)  # newline
    a.mov(3, 0)
    a.cmp(0, 31)
    a.b_cond("ge", "rt_digits")
    a.sub(3, 31, 0)
    a.label("rt_digits")
    a.udiv(4, 3, 7)
    a.msub(5, 4, 7, 3)  # digit = magnitude - quotient * 10
    a.add_imm(5, 5, ord("0"))
    a.sub_imm(21, 21, 1)
    a.strb(5, 21)
    a.mov(3, 4)
    a.cmp(3, 31)
    a.b_cond("ne", "rt_digits")
    a.cmp(0, 31)
    a.b_cond("ge", "rt_stdout")
    a.mov_imm(5, ord("-"))
    a.sub_imm(21, 21, 1)
    a.strb(5, 21)

    # x20 = exit status, x21 = cursor, x22 = bytes left, x23 = fd.
    a.label("rt_stdout")
    a.mov_imm(20, 0)
    a.add_imm(22, 31, 32)
    a.sub(22, 22, 21)
    a.mov_imm(23, 1)
    a.b("rt_write")
    for label, message in _ERRORS.items():
        a.label(label)
        a.mov_imm(20, 1)
        a.adr(21, "msg_" + label)
        a.mov_imm(22, len(message))
        a.mov_imm(23, 2)
        a.b("rt_write")

    # Darwin UNIX traps use x16 for the call number. Carry signals an error.
    # The kernel may clobber both x0 and x1, so restore arguments on retries.
    a.label("rt_write")
    a.mov(0, 23)
    a.mov(1, 21)
    a.mov(2, 22)
    a.mov_imm(16, 4)  # write
    a.svc(0x80)
    a.b_cond("cs", "rt_write_error")
    a.cmp(0, 31)
    a.b_cond("le", "rt_failed")
    a.add(21, 21, 0)
    a.subs(22, 22, 0)
    a.b_cond("ne", "rt_write")
    a.b("rt_exit")

    a.label("rt_write_error")
    a.mov_imm(9, 4)  # EINTR
    a.cmp(0, 9)
    a.b_cond("eq", "rt_write")
    a.label("rt_failed")
    a.mov_imm(20, 1)
    a.label("rt_exit")
    a.mov(0, 20)
    a.mov_imm(16, 1)  # exit
    a.svc(0x80)
    a.b("rt_exit")  # do not fall through to the literal pool
    for label, message in _ERRORS.items():
        a.label("msg_" + label)
        a.literal(message)
