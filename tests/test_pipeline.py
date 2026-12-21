"""Language errors, linker boundaries and end-to-end optimisation invariants."""

from pathlib import Path
import os
import random
import subprocess
import sys
import tempfile
import unittest

from tachyon.arm64 import Assembler, AssemblyError
from tachyon.compiler import compile_source
from tachyon.frontend import CompileError
from tachyon.linker import link
from tachyon.macho import TEXT_OFFSET
from tests.emulator import run


class PipelineTests(unittest.TestCase):
    def test_invalid_even_in_dead_code(self):
        for source in [
            "main() { unknown }", "main() { foo(42) }", "f(x) { x } main() { f() }",
            "main() { 4", "main() { 3 @ 1 }", "main(x) { x }", "f() { 2 }",
            "f(x,x) { x } main() { 0 }", "main() { 0 } main() { 1 }",
            "main() { if 1 { 3 } else { 0 } }", "main() { 9223372036854775808 }",
            "main() { let x = 1 let x = 2 x }", "main() { if 0 < 1 { 5 } else { missing } }",
            "main() { 1 + (2 < 3) }", "main() { if 1 < 2 { 1 } else { 2 == 3 } }",
            "main() { 3 } f(a,b,c,d,e,f,g,h,i) { 0 }",
        ]:
            for release in (False, True):
                with self.subTest(source=source, release=release), self.assertRaises(CompileError):
                    compile_source(source, release=release)

    def test_linker_rejects_bad_symbols(self):
        a = Assembler()
        a.label("fn_main")
        a.bl("missing")
        with self.assertRaisesRegex(AssemblyError, "missing"):
            link([a])
        with self.assertRaisesRegex(AssemblyError, "duplicate"):
            link([a, a])

    def test_tail_call_arguments_are_simultaneous(self):
        source = "swap(a,b,n){if n==0 {a} else {swap(b,a,n-1)}} main(){swap(6,12,101)}"
        for release in (False, True):
            self.assertEqual(run(compile_source(source, release=release).code), (0, b"12\n", b""))

    def test_fold_and_link(self):
        src = "dead() { 3 } main() { let a = 8 if a > 1 { a * 9 } else { dead() } }"
        dev = compile_source(src)
        prod = compile_source(src, release=True)
        self.assertIn("fn_dead", dev.symbols)
        self.assertNotIn("fn_dead", prod.symbols)
        self.assertLess(len(prod.code), len(dev.code))
        for image in (dev, prod):
            section = image.binary[TEXT_OFFSET:TEXT_OFFSET + len(image.code)]
            self.assertEqual(run(section), (0, b"72\n", b""))
        self.assertEqual(prod.binary, compile_source(src, release=True).binary)

    def test_arithmetic_reference(self):
        rng = random.Random(173)
        for _ in range(60):
            x, y = (rng.randint(-500000, 500000) for _ in range(2))
            source = f"main() {{ let x = {x} let y = {y} x * y + x - y }}"
            expected = (0, f"{x * y + x - y}\n".encode(), b"")
            for release in (False, True):
                self.assertEqual(run(compile_source(source, release=release).code), expected)

    def test_command_without_external_tools(self):
        with tempfile.TemporaryDirectory() as folder:
            path, target = Path(folder) / "source.ty", Path(folder) / "out"
            command = [sys.executable, "-m", "tachyon", str(path), "-o", str(target)]
            env = {**os.environ, "PATH": ""}
            path.write_text("main() { 6 * 7 }", encoding="utf-8")
            subprocess.run(command + ["--check"], check=True, env=env)
            self.assertFalse(target.exists())
            for flag, release in [("--dev", False), ("--production", True)]:
                subprocess.run(command + [flag], check=True, env=env)
                self.assertEqual(target.read_bytes(),
                                 compile_source("main() { 6 * 7 }", release=release).binary)
                self.assertTrue(target.stat().st_mode & 0o100)
            previous = target.read_bytes()
            path.write_text("main() { wrong }", encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True, env=env)
            self.assertEqual(result.returncode, 1)
            self.assertIn(":1:10: unknown variable 'wrong'", result.stderr)
            self.assertEqual(target.read_bytes(), previous)
