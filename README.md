# Tachyon

Tachyon is an experimental functional language for Apple Silicon. Its compiler generates ARM64 instructions, links them and writes an ad-hoc signed macOS executable. Development and production share the same type checks, runtime checks and machine-code generator. The production build also runs the Vulcan optimiser.

## Run your first program

On an Apple Silicon Mac with Python 3.9 or newer, run these commands in the repository root.

```sh
python3 -m tachyon examples/factorial.ty -o factorial
./factorial
```

The result is `120`. The compiler uses only the Python standard library. It invokes no C compiler, LLVM, external assembler, linker or signing tool. The resulting executable runs without Python. You can build on Linux, but running these Mach-O executables requires an ARM64 Mac.

```
factorial(n) {
    if n <= 1 { 1 } else { n * factorial(n - 1) }
}

main() { 5 |> factorial }
```

Use `--check` for diagnostics without an output file. Compare the two modes on the same input with these commands.

```sh
python3 -m tachyon examples/fold.ty --dev --stats -o dev
python3 -m tachyon examples/fold.ty --production --stats -o prod
./dev
./prod
```

Both print `930`. Vulcan folds constant arithmetic and removes the unused branch. The executable can remain the same size because macOS uses aligned segments. Successful builds replace the selected output file. An unsuccessful build leaves the previous output untouched.

## What works

- Braces define blocks. A block returns its final expression. Function parameters and results hold signed 64-bit integers. Comparisons produce booleans for conditions.
- Bind local values with `let`. Evaluation is eager and left to right. Names are immutable, and there is no shadowing. A semicolon after a binding can separate a following negative expression. Indentation has no effect.
- Write `x |> f` for `f(x)`. Functions can call later declarations. Self calls in tail position reuse their frame. See [sum.ty](examples/sum.ty).
- Both builds trap on arithmetic overflow, zero divisors and excess stack consumption. Division truncates toward zero. Only the selected branch of an `if` executes.

## Compiler design

1. [The frontend](tachyon/frontend.py) checks every definition, including unreachable code. It rejects unknown names, wrong arity and inconsistent branch types.
2. [Vulcan](tachyon/vulcan.py) propagates constants, simplifies identities, evaluates constant branches and removes unreachable functions. It preserves observable errors, even in unused bindings. The compiler checks the resulting program again.
3. [The backend](tachyon/backend.py) lowers functions into independent, relocatable [ARM64 sections](tachyon/arm64.py). It reserves a fixed frame for each call and keeps the stack aligned.
4. [The linker](tachyon/linker.py) lays out the runtime and functions, resolves PC-relative references, and constructs a [Mach-O image](tachyon/macho.py) with a local ad-hoc signature. It only links Tachyon sections. The image declares Apple's dyld and libSystem for startup. It imports no external functions. The small [runtime](tachyon/runtime.py) uses Darwin system calls for output and exit. Those calls are platform-specific and may change.

## Verification

Run `python3 -m unittest discover -v`. The tests check instruction encodings, relocations, signed pages, diagnostics, arithmetic boundaries and emitted code in a test-only ARM64 simulator. On Apple Silicon, the suite also launches generated programs and verifies the signature with the operating system. Treat native execution as the deciding test for compatibility.

## Scope and direction

This bootstrap supports up to eight parameters per function, up to 4,080 bytes of frame slots, a 512 KiB stack budget and direct branches within ARM64 encoding ranges. It has no heap types, strings, general object-file linking or external package dependencies. Use it for small experiments.

The design priorities are readable functional syntax, fast edits, predictable performance and identical safety rules in both modes. Next steps include measurements on real workloads, ownership checks for heap values, isolated workers with supervision, compatible live upgrades, machine-checked contracts and numerical libraries for parallel and ML workloads. Those remain future work. Current tests do not establish formal correctness or performance parity with other compilers.
