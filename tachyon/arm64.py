"""Small A64 encoder. Operands are X register numbers, offsets are in bytes.

Register 31 denotes SP for address bases and add/sub immediate operands.
It denotes the zero register in arithmetic with register operands. Fail on
unrepresentable operands and relocations instead of silently truncating them.
"""

import struct


class AssemblyError(ValueError):
    """An operand or local relocation cannot be encoded."""


_CONDITION = {
    "eq": 0, "ne": 1, "cs": 2, "hs": 2, "cc": 3, "lo": 3,
    "mi": 4, "pl": 5, "vs": 6, "vc": 7, "hi": 8, "ls": 9,
    "ge": 10, "lt": 11, "gt": 12, "le": 13,
}


def _check(value, low, high, field):
    if type(value) is not int or not low <= value <= high:
        raise AssemblyError(f"{field} must be in [{low}, {high}], got {value!r}")
    return value


def _reg(x):
    return _check(x, 0, 31, "register")


def _signed(value, bits, name):
    limit = 1 << (bits - 1)
    _check(value, -limit, limit - 1, name)
    return value & (2 * limit - 1)


def _scaled(offset, low, high):
    _check(offset, low, high, "offset")
    if offset % 8:
        raise AssemblyError(f"expected a multiple of 8 bytes, got {offset}")
    return offset // 8


class Assembler:
    """Append instructions and resolve local references relative to each PC."""

    def __init__(self):
        self._buf = bytearray()
        self.labels = {}
        self._fixups = []

    @property
    def pos(self):
        return len(self._buf)

    def _word(self, value):
        self._buf.extend(struct.pack("<I", value))

    def label(self, name):
        if name in self.labels:
            raise AssemblyError(f"duplicate label '{name}'")
        self.labels[name] = self.pos

    def literal(self, data: bytes):
        """Embed read-only data after an unconditional branch or termination."""
        self._buf.extend(data)
        self._buf.extend(bytes(-self.pos % 4))

    def _ref(self, target, opcode, kind):
        self._fixups.append((self.pos, target, opcode, kind))
        self._word(0)

    def append_section(self, section):
        """Merge a relocatable code section, deferring resolution until link time."""
        if section is self:
            raise AssemblyError("cannot append a section to itself")
        offset = self.pos
        for name, location in section.labels.items():
            if name in self.labels:
                raise AssemblyError(f"duplicate label '{name}'")
            self.labels[name] = offset + location
        self._fixups.extend((pc + offset, name, op, kind)
                            for pc, name, op, kind in section._fixups)
        self._buf.extend(section._buf)

    def finish(self) -> bytes:
        result = self._buf.copy()
        for pc, name, opcode, kind in self._fixups:
            if name not in self.labels:
                raise AssemblyError(f"undefined label '{name}'")
            delta = self.labels[name] - pc
            if kind == "adr":
                # ADR splits the signed byte displacement into immlo and immhi.
                imm = _signed(delta, 21, f"ADR to '{name}'")
                field = ((imm & 3) << 29) | ((imm >> 2) << 5)
            else:
                if delta % 4:
                    raise AssemblyError(f"unaligned branch target '{name}'")
                if kind == "conditional":
                    field = _signed(delta // 4, 19, f"conditional branch to '{name}'") << 5
                else:
                    field = _signed(delta // 4, 26, f"branch to '{name}'")
            struct.pack_into("<I", result, pc, opcode | field)
        return bytes(result)

    def b(self, name):
        self._ref(name, 0x14000000, "branch")

    def bl(self, name):
        self._ref(name, 0x94000000, "branch")

    def b_cond(self, cond, name):
        if cond not in _CONDITION:
            raise AssemblyError(f"unknown branch condition '{cond}'")
        self._ref(name, 0x54000000 | _CONDITION[cond], "conditional")

    def adr(self, rd, name):
        self._ref(name, 0x10000000 | _reg(rd), "adr")

    def ret(self, rn=30):
        self._word(0xD65F0000 | (_reg(rn) << 5))

    def svc(self, imm):
        self._word(0xD4000001 | (_check(imm, 0, 65535, "SVC immediate") << 5))

    def mov(self, rd, rn):
        # ORR Xd, XZR, Xn. Use add_imm(..., 0) for transfers involving SP.
        self._word(0xAA0003E0 | (_check(rn, 0, 30, "source register") << 16)
                   | _check(rd, 0, 30, "destination register"))

    def mov_imm(self, rd, value):
        """Emit MOVZ for the first nonzero halfword, then MOVK for the rest."""
        _check(rd, 0, 30, "destination register")
        _check(value, -(1 << 63), (1 << 64) - 1, "64-bit constant")
        start = self.pos
        for half in range(4):
            part = (value >> (16 * half)) & 0xFFFF
            if part or (half == 0 and value == 0):
                base = 0xD2800000 if self.pos == start else 0xF2800000
                self._word(base | (half << 21) | (part << 5) | rd)

    def _three(self, base, rd, rn, rm):
        self._word(base | (_reg(rm) << 16) | (_reg(rn) << 5) | _reg(rd))

    def add(self, rd, rn, rm):
        self._three(0x8B000000, rd, rn, rm)

    def adds(self, rd, rn, rm):
        self._three(0xAB000000, rd, rn, rm)

    def sub(self, rd, rn, rm):
        self._three(0xCB000000, rd, rn, rm)

    def subs(self, rd, rn, rm):
        self._three(0xEB000000, rd, rn, rm)

    def cmp(self, rn, rm):
        self.subs(31, rn, rm)

    def mul(self, rd, rn, rm):
        self._three(0x9B007C00, rd, rn, rm)

    def smulh(self, rd, rn, rm):
        self._three(0x9B407C00, rd, rn, rm)

    def sdiv(self, rd, rn, rm):
        self._three(0x9AC00C00, rd, rn, rm)

    def udiv(self, rd, rn, rm):
        self._three(0x9AC00800, rd, rn, rm)

    def msub(self, rd, rn, rm, ra):
        self._three(0x9B008000 | (_reg(ra) << 10), rd, rn, rm)

    def asr(self, rd, rn, shift):
        self._word(0x9340FC00 | (_check(shift, 0, 63, "shift") << 16)
                   | (_reg(rn) << 5) | _reg(rd))

    def _imm12(self, base, rd, rn, imm):
        field = _check(imm, 0, 4095, "immediate")
        self._word(base | (field << 10) | (_reg(rn) << 5) | _reg(rd))

    def add_imm(self, rd, rn, imm):
        self._imm12(0x91000000, rd, rn, imm)

    def sub_imm(self, rd, rn, imm):
        self._imm12(0xD1000000, rd, rn, imm)

    def ldr(self, rt, rn, offset=0):
        self._imm12(0xF9400000, rt, rn, _scaled(offset, 0, 32760))

    def str(self, rt, rn, offset=0):
        self._imm12(0xF9000000, rt, rn, _scaled(offset, 0, 32760))

    def strb(self, rt, rn, offset=0):
        self._imm12(0x39000000, rt, rn, offset)

    def _pair(self, base, rt, rt2, rn, offset):
        if rn != 31 and rn in (rt, rt2):
            raise AssemblyError("pair writeback cannot overlap an operand")
        field = _scaled(offset, -512, 504) & 0x7F
        self._word(base | (field << 15) | (_reg(rt2) << 10)
                   | (_reg(rn) << 5) | _reg(rt))

    def stp_pre(self, rt, rt2, rn, offset):
        self._pair(0xA9800000, rt, rt2, rn, offset)

    def ldp_post(self, rt, rt2, rn, offset):
        if rt == rt2:
            raise AssemblyError("LDP destinations must be different")
        self._pair(0xA8C00000, rt, rt2, rn, offset)
