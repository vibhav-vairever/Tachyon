"""One checked language and one native backend for both compilation modes."""

from .backend import Function
from .frontend import CompileError, Parser, check
from .linker import Image, link
from .vulcan import optimise


def compile_source(source: str, *, release: bool = False) -> Image:
    try:
        functions = Parser(source).program()
        check(functions)
        if release:
            functions = optimise(functions)
            check(functions)
        return link(Function(key).lower(params, body)
                    for key, (_, params, body) in functions.items())
    except RecursionError as error:
        raise CompileError("expression nesting limit exceeded") from error
