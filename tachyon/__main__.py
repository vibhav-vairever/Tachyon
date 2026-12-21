"""Command line interface. Run from the repository root with python3 -m tachyon."""

import argparse
import os
from pathlib import Path
import sys
import tempfile

from .compiler import compile_source
from .frontend import CompileError, Parser, check


def publish(path, data):
    # A new inode avoids stale macOS code signature cache entries on rebuild.
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        tmp = Path(directory) / "program"
        tmp.write_bytes(data)
        tmp.chmod(0o755)
        os.replace(tmp, path)


def main():
    parser = argparse.ArgumentParser(prog="tachyon", description="Build an ARM64 Mac executable")
    parser.add_argument("source", type=Path)
    parser.add_argument("-o", "--output", type=Path, default=Path("a.out"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--release", "--production", action="store_true",
                      help="optimise with Vulcan before emitting machine code")
    mode.add_argument("--dev", action="store_true", help="development build (default)")
    mode.add_argument("--check", action="store_true", help="check the source without writing a file")
    parser.add_argument("--stats", action="store_true", help="report code and executable sizes")
    args = parser.parse_args()
    try:
        source = args.source.read_text(encoding="utf-8")
        if args.check:
            check(Parser(source).program())
            return 0
        if args.output.resolve() == args.source.resolve():
            raise CompileError("output would overwrite your source. Choose a different -o path")
        image = compile_source(source, release=args.release)
        publish(args.output, image.binary)
        if args.stats:
            mode_name = "release" if args.release else "dev"
            print(f"{mode_name} arm64-macos | {len(image.code)} bytes of code and literals | "
                  f"{len(image.binary)} bytes on disk", file=sys.stderr)
        return 0
    except (OSError, CompileError, ValueError, RecursionError) as error:
        print(f"{args.source}:{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
