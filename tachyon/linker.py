"""Link Tachyon's in-memory code sections directly into a macOS executable."""

from dataclasses import dataclass

from .arm64 import Assembler
from .macho import build_executable
from .runtime import emit_runtime


@dataclass(frozen=True)
class Image:
    code: bytes
    binary: bytes
    symbols: dict[str, int]


def link(sections):
    layout = Assembler()
    emit_runtime(layout)
    for section in sections:
        layout.append_section(section)
    code = layout.finish()
    return Image(code, build_executable(code, layout.labels["entry"]), dict(layout.labels))
