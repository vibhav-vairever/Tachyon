"""Cross-check both compiler modes, including actual Mach-O execution on Apple Silicon."""

import platform
import subprocess
import tempfile
import unittest
from pathlib import Path

from tachyon.compiler import compile_source
from tests.emulator import run


APPLE_SILICON = platform.system() == "Darwin" and platform.machine() == "arm64"
MIN = -(1 << 63)
MAX = (1 << 63) - 1


def native(binary):
    # Each executable gets a fresh inode, including successive builds of the same source.
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "program"
        path.write_bytes(binary)
        path.chmod(0o700)
        result = subprocess.run([str(path)], capture_output=True, timeout=10)
        return result.returncode, result.stdout, result.stderr


class ProgramTests(unittest.TestCase):
    def check_program(self, source, expected):
        for release in (False, True):
            with self.subTest(source=source, release=release):
                program = compile_source(source, release=release)
                actual = run(program.code)
                self.assertEqual(actual, expected)
                if APPLE_SILICON:
                    self.assertEqual(native(program.binary), actual)

    def test_values(self):
        for source, value in [
            ("square(x){x*x}main(){4|>square|>square}", 256),
            ("square(x) { x * x } main() { 4 |> square // again\n |> square }", 256),
            ("main() { let x = 20 let y = 3 x + y * 4 }", 32),
            ("main() { diff(diff(10, 2), diff(8, 5)) } diff(a, b) { a - b }", 5),
            ("fib(n) { if n <= 1 { n } else { fib(n-1) + fib(n-2) } } main() { fib(10) }", 55),
            ("main() { if 0 == 0 { 42 } else { 1 / 0 } }", 42),
            ("pick(x) { if x < 0 { 1 / x } else { 9 } } main() { pick(0) }", 9),
            (f"main() {{ {MAX} - 1 + 1 }}", MAX),
            (f"main() {{ {MIN} }}", MIN),
            (f"main() {{ {MIN} % -1 }}", 0),
            (f"main() {{ if {MIN} < {MAX} {{ 1 }} else {{ 0 }} }}", 1),
            ("main() { -7 / 3 }", -2),
            ("main() { -7 % 3 }", -1),
            ("main() { -4611686018427387904 * 2 }", MIN),
        ]:
            self.check_program(source, (0, f"{value}\n".encode(), b""))

    def test_traps_and_evaluation_order(self):
        overflow = b"integer overflow\n"
        zero = b"division by zero\n"
        for expr, message in [
            (f"{MAX} + 1", overflow),
            (f"{MIN} - 1", overflow),
            (f"-({MIN})", overflow),
            ("4611686018427387904 * 2", overflow),
            (f"{MIN} / -1", overflow),
            ("1 / 0", zero),
            ("1 % 0", zero),
            ("0 * (1 / 0)", zero),
            ("let unused = 1 / 0 7", zero),
            (f"(1 / 0) + ({MAX} + 1)", zero),
            (f"({MAX} + 1) + (1 / 0)", overflow),
        ]:
            self.check_program(f"main() {{ {expr} }}", (1, b"", message))

    def test_stack_guard(self):
        source = "deep(n) { if n == 0 { 0 } else { deep(n - 1) + 1 } } main() { deep(50000) }"
        self.check_program(source, (1, b"", b"stack limit exceeded\n"))

    def test_interrupted_and_short_writes(self):
        for release in (False, True):
            with self.subTest(release=release):
                program = compile_source(f"main() {{ {MIN} }}", release=release)
                actual = run(program.code, interrupt_once=True, write_limit=2)
                self.assertEqual(actual, (0, f"{MIN}\n".encode(), b""))
