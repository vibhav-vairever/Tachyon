"""Vulcan's rewrites, including cases where folding would hide a trap."""

import unittest

from tachyon.frontend import Parser
from tachyon.vulcan import optimise


MIN = -(1 << 63)
MAX = (1 << 63) - 1


def folded(expr):
    return optimise(Parser(f"main() {{ {expr} }}").program())["main"][2]


class VulcanTests(unittest.TestCase):
    def test_integer_folding(self):
        for expr, expected in [
            ("let x = -3 let y = x * x y + x - 1", 5),
            ("-7 / 3", -2), ("7 / -3", -2), ("-7 / -3", 2),
            ("-7 % 3", -1), ("7 % -3", 1), ("-7 % -3", -1),
            (f"{MIN} % -1", 0), (f"{MAX} / 3", MAX // 3),
            (f"-{MAX} - 1", MIN), ("0" * 5000 + "3 + 4", 7),
        ]:
            with self.subTest(expr=expr):
                node = folded(expr)
                self.assertEqual((node.kind, node.token.text), ("integer", str(expected)))

    def test_comparisons_and_branch_removal(self):
        for op in ("==", "!=", "<", "<=", ">", ">="):
            with self.subTest(op=op):
                expr = f"let x = 5 - 7 let ok = x {op} -2 if ok {{ 9 }} else {{ 6 }}"
                self.assertEqual(folded(expr).token.text, "9" if op in ("==", "<=", ">=") else "6")

    def test_identity_rules_keep_only_input(self):
        program = Parser("f(x) { 1 * (0 + x + 0 - 0) * 1 / 1 } main() { f(2) }").program()
        node = optimise(program)["f"][2]
        self.assertEqual((node.kind, node.token.text), ("variable", "x"))

    def test_traps_are_deferred_to_runtime(self):
        for expr in [f"{MAX} + 1", f"{MIN} - 1", f"-({MIN})", f"{MAX} * 2",
                     f"{MIN} / -1", "1 / 0", "1 % 0", "0 * (1 / 0)", "(1 / 0) % 1"]:
            with self.subTest(expr=expr):
                self.assertIn(folded(expr).kind, ("binary", "negate"))

    def test_eager_bindings_keep_source_order(self):
        block = folded(f"let x = 1 / 0 let y = {MAX} + 1 let z = 2 z")
        self.assertEqual(block.kind, "block")
        self.assertEqual([n.token.text for n in block.args], ["x", "y", "2"])

    def test_reachable_calls_after_folding(self):
        program = Parser("""
            a(x) { if x == 0 { 0 } else { b(x - 1) } }
            dead() { dead() }
            main() { let unused = if 1 > 2 { dead() } else { a(2) } 7 }
            b(x) { a(x) }
        """).program()
        live = optimise(program)
        self.assertEqual(list(live), ["a", "main", "b"])
        self.assertEqual(live["main"][2].args[0].args[0].token.text, "a")
        self.assertIn("dead", program)
        self.assertEqual(optimise(live), live)
