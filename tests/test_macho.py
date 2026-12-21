"""Check Mach-O and ad-hoc signing independently of the compiler and backend."""

from hashlib import sha256
from pathlib import Path
import platform
from struct import unpack_from
import subprocess
import tempfile
import unittest

from tachyon.macho import TEXT_OFFSET, build_executable


# A valid main() returning 42. No generated runtime needed for this smoke test.
RETURN_42 = bytes.fromhex("40058052 c0035fd6")
NOP = bytes.fromhex("1f2003d5")


class MachOTests(unittest.TestCase):
    def commands(self, image):
        header = unpack_from("<8I", image)
        self.assertEqual(header[:4], (0xFEEDFACF, 0x0100000C, 0, 2))
        self.assertTrue(header[6] & 0x200000)  # position independent
        result = {}
        pos = 32
        for _ in range(header[4]):
            kind, size = unpack_from("<II", image, pos)
            self.assertGreaterEqual(size, 8)
            self.assertEqual(size % 8, 0)
            self.assertLessEqual(pos + size, TEXT_OFFSET)
            key = kind
            if kind == 0x19:
                key = image[pos + 8:pos + 24].rstrip(b"\0")
            self.assertNotIn(key, result)
            result[key] = image[pos:pos + size]
            pos += size
        self.assertEqual(pos, 32 + header[5])
        return result

    def test_layout(self):
        code = NOP + RETURN_42
        image = build_executable(code, 4)
        cmds = self.commands(image)
        base = 0x100000000
        self.assertEqual(unpack_from("<4Q2I", cmds[b"__PAGEZERO"], 24),
                         (0, base, 0, 0, 0, 0))
        text = cmds[b"__TEXT"]
        self.assertEqual(unpack_from("<4Q4I", text, 24),
                         (base, 16384, 0, 16384, 5, 5, 1, 0))
        self.assertEqual(text[72:88].rstrip(b"\0"), b"__text")
        self.assertEqual(unpack_from("<QQII", text, 104),
                         (base + TEXT_OFFSET, len(code), TEXT_OFFSET, 2))
        self.assertEqual(image[TEXT_OFFSET:TEXT_OFFSET + len(code)], code)
        self.assertEqual(unpack_from("<QQ", cmds[0x80000028], 8), (TEXT_OFFSET + 4, 0))
        self.assertEqual(cmds[0x0E][12:].rstrip(b"\0"), b"/usr/lib/dyld")
        self.assertEqual(cmds[0x0C][24:].rstrip(b"\0"), b"/usr/lib/libSystem.B.dylib")
        self.assertEqual(unpack_from("<II", cmds[0x32], 8), (1, 11 << 16))
        self.assertEqual(cmds[0x80000022][8:], bytes(40))  # no dyld fixups
        symoff, count, stroff, size = unpack_from("<4I", cmds[0x02], 8)
        self.assertEqual(count, 1)
        self.assertEqual(unpack_from("<IBBHQ", image, symoff),
                         (1, 0x0E, 1, 0, base + TEXT_OFFSET + 4))
        self.assertEqual(image[stroff:stroff + size].strip(b"\0"), b"_main")
        self.assertEqual(unpack_from("<6I", cmds[0x0B], 8), (0, 1, 1, 0, 1, 0))

    def test_signed_pages_and_segment_boundaries(self):
        # Include an exact fit, one word over the boundary and a large
        # executable whose hashes span multiple __LINKEDIT pages.
        for words in (2, (16384 - TEXT_OFFSET) // 4, (16384 - TEXT_OFFSET) // 4 + 1, 600000):
            with self.subTest(words=words):
                code = NOP * (words - 2) + RETURN_42
                image = build_executable(code)
                cmds = self.commands(image)
                text_size = ((TEXT_OFFSET + len(code) + 16383) // 16384) * 16384
                tail = len(image) - text_size
                self.assertEqual(unpack_from("<4Q2I", cmds[b"__LINKEDIT"], 24),
                                 (0x100000000 + text_size, (tail + 16383) // 16384 * 16384,
                                  text_size, tail, 1, 1))
                limit, size = unpack_from("<II", cmds[0x1D], 8)
                self.assertEqual(limit + size, len(image))
                self.assertEqual(limit % 16, 0)
                self.assertGreater(limit, text_size)
                self.assertEqual(unpack_from(">5I", image, limit),
                                 (0xFADE0CC0, size, 1, 0, 20))
                directory = image[limit + 20:]
                slots = (limit + 4095) // 4096
                self.assertEqual(unpack_from(">4I", directory),
                                 (0xFADE0C02, size - 20, 0x20400, 0x20002))
                hashes, ident = unpack_from(">II", directory, 16)
                self.assertEqual(ident, 88)
                self.assertEqual(directory[ident:hashes], b"tachyon-macos-arm64\0")
                self.assertEqual(unpack_from(">3I4B", directory, 24),
                                 (0, slots, limit, 32, 2, 0, 12))
                self.assertEqual(unpack_from(">3Q", directory, 64), (0, text_size, 1))
                self.assertEqual(hashes + 32 * slots, len(directory))
                for i in range(slots):
                    page = image[4096 * i:min(4096 * (i + 1), limit)]
                    start = hashes + 32 * i
                    self.assertEqual(sha256(page).digest(), directory[start:start + 32])

    def test_deterministic_and_entry_sensitive(self):
        code = NOP + RETURN_42
        image = build_executable(code)
        self.assertEqual(image, build_executable(code))
        self.assertNotEqual(self.commands(image)[0x1B], self.commands(build_executable(code, 4))[0x1B])

    def test_reject_invalid_code_and_entry(self):
        for code, offset in ((b"", 0), (b"abc", 0), (RETURN_42, 2),
                             (RETURN_42, -4), (RETURN_42, len(RETURN_42))):
            with self.subTest(offset=offset, size=len(code)), self.assertRaises(ValueError):
                build_executable(code, offset)

    @unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64",
                         "requires native Apple Silicon macOS")
    def test_apple_loader_and_signature(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "return42"
            path.write_bytes(build_executable(RETURN_42))
            path.chmod(0o755)
            subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(path)],
                           check=True, timeout=15)
            self.assertEqual(subprocess.run([str(path)], timeout=10).returncode, 42)
