"""A64 instruction encodings and PC-relative relocation boundaries."""

import struct
import unittest

from tachyon.arm64 import Assembler, AssemblyError
from tachyon.runtime import emit_runtime


def words(asm):
    return struct.unpack(f"<{asm.pos // 4}I", asm.finish())


class EncodingTests(unittest.TestCase):
    def test_frame_and_return(self):
        a = Assembler()
        a.stp_pre(29, 30, 31, -16)
        a.add_imm(29, 31, 0)
        a.sub_imm(31, 31, 16)
        a.str(1, 31, 8)
        a.ldr(0, 31, 8)
        a.add_imm(31, 31, 16)
        a.ldp_post(29, 30, 31, 16)
        a.ret()
        self.assertEqual(words(a), (
            0xA9BF7BFD, 0x910003FD, 0xD10043FF, 0xF90007E1,
            0xF94007E0, 0x910043FF, 0xA8C17BFD, 0xD65F03C0,
        ))

    def test_integer_operations(self):
        a = Assembler()
        a.mov(0, 3)
        a.add(0, 1, 2)
        a.adds(0, 1, 2)
        a.sub(0, 1, 2)
        a.subs(0, 1, 2)
        a.cmp(1, 2)
        a.mul(0, 1, 2)
        a.smulh(0, 1, 2)
        a.sdiv(0, 1, 2)
        a.udiv(0, 1, 2)
        a.msub(0, 1, 2, 3)
        a.asr(0, 1, 63)
        a.strb(5, 10, 32)
        a.svc(0x80)
        self.assertEqual(words(a), (
            0xAA0303E0, 0x8B020020, 0xAB020020, 0xCB020020, 0xEB020020,
            0xEB02003F, 0x9B027C20, 0x9B427C20, 0x9AC20C20, 0x9AC20820,
            0x9B028C20, 0x937FFC20, 0x39008145, 0xD4001001,
        ))

    def test_move_immediate_skips_zero_halfwords(self):
        a = Assembler()
        a.mov_imm(1, 0)
        a.mov_imm(2, -(1 << 63))
        a.mov_imm(3, 0x0001_0000_0002_0000)
        self.assertEqual(words(a), (0xD2800001, 0xD2F00002, 0xD2A00043, 0xF2E00023))

    def test_reject_bad_operands_before_emission(self):
        a = Assembler()
        for emit, args in [
            (a.mov_imm, (0, 1 << 64)), (a.mov_imm, (0, -(1 << 63) - 1)),
            (a.add, (32, 0, 1)), (a.add, (0, -1, 1)), (a.asr, (1, 1, 64)),
            (a.ldr, (0, 31, 3)), (a.str, (1, 31, 32768)),
            (a.ldp_post, (0, 0, 31, 16)), (a.stp_pre, (1, 2, 1, -16)),
            (a.ldp_post, (0, 1, 31, 512)), (a.stp_pre, (0, 1, 31, -520)),
            (a.b_cond, ("bad", "target")), (a.svc, (65536,)),
            (a.add_imm, (0, 1, 4096)), (a.sub_imm, (1, 0, -1)),
        ]:
            with self.subTest(name=emit.__name__, args=args):
                with self.assertRaises(AssemblyError):
                    emit(*args)
                self.assertEqual(a.pos, 0)


class RelocationTests(unittest.TestCase):
    def test_relative_to_current_pc(self):
        a = Assembler()
        a.label("start")
        a.bl("end")
        a.b_cond("ne", "start")
        a.b("start")
        a.adr(6, "start")
        a.label("end")
        a.adr(1, "data")
        a.ret()
        a.label("data")
        a.literal(b"x")
        self.assertEqual(words(a), (
            0x94000004, 0x54FFFFE1, 0x17FFFFFE, 0x10FFFFA6,
            0x10000041, 0xD65F03C0, 0x78,
        ))
        self.assertEqual(a.finish(), a.finish())

    def test_missing_or_repeated_label(self):
        a = Assembler()
        a.bl("work")
        with self.assertRaisesRegex(AssemblyError, "undefined"):
            a.finish()
        a.label("work")
        with self.assertRaisesRegex(AssemblyError, "duplicate"):
            a.label("work")

    def test_oversized_displacements_are_rejected(self):
        for kind, offset in [("b", 1 << 27), ("b", -(1 << 27) - 4),
                             ("cond", 1 << 20), ("adr", 1 << 20), ("bl", 2)]:
            with self.subTest(kind=kind, offset=offset):
                a = Assembler()
                if kind == "adr":
                    a.adr(0, "target")
                elif kind == "cond":
                    a.b_cond("eq", "target")
                else:
                    getattr(a, kind)("target")
                # Synthetic addresses avoid allocating a 128 MiB test image.
                a.labels["target"] = offset
                with self.assertRaises(AssemblyError):
                    a.finish()

    def test_entry_and_runtime_alignment(self):
        a = Assembler()
        emit_runtime(a)
        self.assertEqual(a.labels["entry"], 0)
        self.assertTrue(all(offset % 4 == 0 for offset in a.labels.values()))
        with self.assertRaisesRegex(AssemblyError, "fn_main"):
            a.finish()
        with self.assertRaises(AssemblyError):
            emit_runtime(a)
        a.label("fn_main")
        a.ret()
        self.assertEqual(len(a.finish()), a.pos)


if __name__ == "__main__":
    unittest.main()
