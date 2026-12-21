"""Write a position-independent arm64 macOS executable from resolved code.

Input is one instruction stream with no external symbols, absolute pointers
or data sections. Darwin starts it via dyld's LC_MAIN. The loader still
requires a libSystem dependency, even when no symbols are imported.

Format references in Apple's xnu tree:
    EXTERNAL_HEADERS/mach-o/loader.h
    osfmk/kern/cs_blobs.h
"""

from hashlib import sha256
from struct import Struct, pack


_BASE = 1 << 32  # __PAGEZERO guards the low 4 GiB
_VM_PAGE = 16384
TEXT_OFFSET = 4096  # fixed file offset of the first instruction
_MACOS_11 = 11 << 16
_MH_EXECUTE = 2
_CPU_ARM64 = 0x0100000C
_MH_FLAGS = 0x200085  # PIE, TWOLEVEL, DYLDLINK, NOUNDEFS

_LC_SEGMENT_64 = 0x19
_LC_DYLD_INFO_ONLY = 0x80000022
_LC_SYMTAB = 0x02
_LC_DYSYMTAB = 0x0B
_LC_LOAD_DYLINKER = 0x0E
_LC_UUID = 0x1B
_LC_BUILD_VERSION = 0x32
_LC_MAIN = 0x80000028
_LC_LOAD_DYLIB = 0x0C
_LC_CODE_SIGNATURE = 0x1D

# The code signature is big-endian even though Mach-O here is little-endian.
# The signature's hashing granularity is independent of the CPU's VM page.
_HASH_LOG2 = 12
_HASH_PAGE = 1 << _HASH_LOG2
_HASH_SIZE = sha256().digest_size
_IDENTIFIER = b"tachyon-macos-arm64\0"
_SUPERBLOB = Struct(">5I")  # header plus one CodeDirectory index
_DIRECTORY = Struct(">9I4B4I4Q")  # CodeDirectory v0x20400


def _round_up(value: int, block: int) -> int:
    return (value + block - 1) // block * block


def _signature_header(limit: int, text_size: int) -> tuple[bytes, int]:
    """Size and write signature metadata before the Mach header is final."""
    pages = _round_up(limit, _HASH_PAGE) // _HASH_PAGE
    hash_offset = _DIRECTORY.size + len(_IDENTIFIER)
    size = hash_offset + pages * _HASH_SIZE
    index = _SUPERBLOB.pack(0xFADE0CC0, _SUPERBLOB.size + size, 1, 0, _SUPERBLOB.size)
    directory = _DIRECTORY.pack(
        0xFADE0C02, size, 0x20400, 0x20002,  # ad hoc, linker signed
        hash_offset, _DIRECTORY.size, 0, pages, limit,
        _HASH_SIZE, 2, 0, _HASH_LOG2,  # SHA-256
        0, 0, 0, 0, 0,  # reserved, scatter, team, reserved, codeLimit64
        0, text_size, 1,  # main executable segment
    )
    return index + directory + _IDENTIFIER, _SUPERBLOB.size + size


def _command(kind: int, payload: bytes) -> bytes:
    padded = _round_up(len(payload), 8)
    return pack("<II", kind, 8 + padded) + payload.ljust(padded, b"\0")


def _segment(name: bytes, address: int, vm_size: int, offset: int,
             file_size: int, protection: int, section: bytes = b"") -> bytes:
    body = pack("<16s4Q4I", name, address, vm_size, offset, file_size,
                protection, protection, int(bool(section)), 0)
    return _command(_LC_SEGMENT_64, body + section)


def build_executable(code: bytes, entry_offset: int = 0) -> bytes:
    """Link a code buffer, with a byte offset into it, into a signed image."""
    if not code or len(code) % 4:
        raise ValueError("arm64 code must contain whole 4-byte instructions")
    if entry_offset % 4 or not 0 <= entry_offset < len(code):
        raise ValueError("entry must point to an instruction inside the code")

    text_size = _round_up(TEXT_OFFSET + len(code), _VM_PAGE)
    if text_size >= 1 << 32:
        raise ValueError("image exceeds the 32-bit Mach-O file offset limit")
    entry = TEXT_OFFSET + entry_offset
    # One local nlist_64 entry for debuggers. The loader needs no fixups.
    symbol = pack("<IBBHQ", 1, 0x0E, 1, 0, _BASE + entry)
    strings = b"\0_main\0".ljust(16, b"\0")
    signature_offset = text_size + len(symbol) + len(strings)
    metadata, signature_size = _signature_header(signature_offset, text_size)
    linkedit_size = signature_offset - text_size + signature_size

    section = pack(
        "<16s16sQQ8I", b"__text", b"__TEXT", _BASE + TEXT_OFFSET, len(code),
        TEXT_OFFSET, 2, 0, 0, 0x80000400, 0, 0, 0,  # aligned, instructions only
    )
    # Stable per input. Include the entry so a change in entry changes the UUID.
    digest = sha256(pack("<Q", entry))
    digest.update(code)
    commands = [
        _segment(b"__PAGEZERO", 0, _BASE, 0, 0, 0),
        _segment(b"__TEXT", _BASE, text_size, 0, text_size, 5, section),
        _segment(b"__LINKEDIT", _BASE + text_size, _round_up(linkedit_size, _VM_PAGE),
                 text_size, linkedit_size, 1),
        _command(_LC_DYLD_INFO_ONLY, bytes(40)),
        _command(_LC_SYMTAB, pack("<4I", text_size, 1, text_size + len(symbol), len(strings))),
        _command(_LC_DYSYMTAB, pack("<6I", 0, 1, 1, 0, 1, 0) + bytes(48)),
        _command(_LC_LOAD_DYLINKER, pack("<I", 12) + b"/usr/lib/dyld\0"),
        _command(_LC_UUID, digest.digest()[:16]),
        _command(_LC_BUILD_VERSION, pack("<4I", 1, _MACOS_11, _MACOS_11, 0)),
        _command(_LC_MAIN, pack("<QQ", entry, 0)),
        _command(_LC_LOAD_DYLIB,
                 pack("<4I", 24, 2, 1 << 16, 1 << 16) + b"/usr/lib/libSystem.B.dylib\0"),
        _command(_LC_CODE_SIGNATURE, pack("<II", signature_offset, signature_size)),
    ]
    load_commands = b"".join(commands)
    header = pack("<8I", 0xFEEDFACF, _CPU_ARM64, 0, _MH_EXECUTE,
                  len(commands), len(load_commands), _MH_FLAGS, 0)
    if len(header) + len(load_commands) > TEXT_OFFSET:
        raise ValueError("Mach-O load commands overlap the code")
    text = (header + load_commands).ljust(TEXT_OFFSET, b"\0") + code
    image = text.ljust(text_size, b"\0") + symbol + strings

    # Finalise load commands *before* hashing. The last partial page stops at
    # the start of the signature, with no synthetic padding in its digest.
    slots = b"".join(sha256(image[i:i + _HASH_PAGE]).digest()
                     for i in range(0, len(image), _HASH_PAGE))
    return image + metadata + slots
