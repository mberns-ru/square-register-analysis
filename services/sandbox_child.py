"""Runs one piece of analyst-written pandas code in this (separate, short-lived) process. Started by
services/sandbox.py as `python -I sandbox_child.py`; self-contained on purpose (no app imports, so nothing of the app
is reachable from the code).

Reads a pickle {"code", "tx", "items", "cpu_seconds"} from stdin (written by the app, so trusted) and writes JSON
{"ok", "result" | "error", "printed"} to stdout. JSON, not pickle, so nothing the code makes can run in the app.

Layers, each on its own enough to stop the obvious escapes:
1. Static check of the code: no imports outside an allow-list, no class definitions, no names or attributes that
   start with "_", no attributes that reach frames, files or the interpreter (see BLOCKED_ATTRS / BLOCKED_PREFIXES).
2. A small set of builtins (no open, eval, exec, getattr, type, vars...); `import` returns guarded modules that hand
   out only allowed submodules and refuse file and network functions.
3. The process itself: no network (socket creation fails), no files (writing any byte fails: RLIMIT_FSIZE=0), no
   new processes, a CPU-time limit, a memory limit where the OS enforces one, and an empty working directory. The app
   also kills it after a wall-clock timeout.
"""

from __future__ import annotations

import ast
import io
import json
import math
import pickle
import sys
import types

ALLOWED_MODULES = {
    "math", "statistics", "itertools", "collections", "datetime", "functools", "re", "json",
    "numpy", "numpy.linalg", "numpy.random",
    "pandas", "pandas.tseries", "pandas.tseries.offsets",
    "scipy", "scipy.stats", "scipy.optimize", "scipy.cluster", "scipy.cluster.vq",
    "sklearn", "sklearn.linear_model", "sklearn.cluster", "sklearn.preprocessing", "sklearn.metrics",
    "sklearn.tree", "sklearn.ensemble", "sklearn.decomposition", "sklearn.model_selection",
}
# Attributes that reach frames, code, the interpreter, files or string-driven evaluation.
BLOCKED_ATTRS = {
    "gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "ag_frame", "ag_code", "f_globals", "f_locals",
    "f_builtins", "f_back", "f_code", "tb_frame", "tb_next", "co_code", "func_globals", "mro", "format",
    "format_map", "eval", "query", "style", "plot", "hist", "boxplot", "tofile", "fromfile", "memmap", "dump",
    "dumps", "load", "loads", "save", "savez", "savez_compressed", "savetxt", "loadtxt", "genfromtxt",
    "fromregex", "DataSource", "ctypeslib", "lib", "testing", "f2py", "distutils", "io", "HDFStore", "ExcelWriter",
    "ExcelFile", "set_option", "option_context", "options", "system", "popen", "modules",
}
BLOCKED_PREFIXES = ("_", "read_", "to_", "fetch_", "load_", "open")
ALLOWED_TO = {"to_dict", "to_frame", "to_numpy", "to_list", "to_period", "to_timestamp", "to_datetime",
              "to_timedelta", "to_numeric", "to_offset", "to_records"}
SAFE_BUILTINS = [
    "abs", "all", "any", "bool", "dict", "divmod", "enumerate", "filter", "float", "frozenset", "int", "isinstance",
    "len", "list", "map", "max", "min", "next", "pow", "range", "repr", "reversed", "round", "set", "slice", "sorted",
    "str", "sum", "tuple", "zip", "True", "False", "None",
    "Exception", "ValueError", "KeyError", "IndexError", "TypeError", "ZeroDivisionError", "ArithmeticError",
    "StopIteration",
]
MAX_PRINTED = 4000
# Columns that identify a sale, a customer or a person: a result may group by them but not hand them back.
ID_COLUMNS = {"Transaction ID", "Payment ID", "Customer ID", "Customer Name", "Customer Reference ID", "Deposit ID",
              "Staff Name", "Details", "Token"}


class Refused(Exception):
    """The code does something the sandbox doesn't allow."""


def _attr_ok(name: str) -> bool:
    if name in ALLOWED_TO:
        return True
    return name not in BLOCKED_ATTRS and not name.startswith(BLOCKED_PREFIXES)


def check(code: str) -> ast.Module:
    """Parse and refuse anything outside the allowed subset of Python."""
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as e:
        raise Refused(f"syntax error on line {e.lineno}: {e.msg}") from None
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith,
                             ast.Global, ast.Nonlocal)):
            raise Refused(f"{type(node).__name__} isn't allowed")
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name not in ALLOWED_MODULES:
                    raise Refused(f"import {a.name} isn't allowed (allowed: {', '.join(sorted(ALLOWED_MODULES))})")
        if isinstance(node, ast.ImportFrom):
            if node.level or node.module not in ALLOWED_MODULES:
                raise Refused(f"import from {node.module} isn't allowed")
            for a in node.names:
                if a.name == "*" or not _attr_ok(a.name):
                    raise Refused(f"importing {a.name} isn't allowed")
        if isinstance(node, ast.Attribute) and not _attr_ok(node.attr):
            raise Refused(f"the attribute .{node.attr} isn't allowed")
        if isinstance(node, ast.Name) and node.id.startswith("_") and node.id != "_":
            raise Refused(f"the name {node.id} isn't allowed (names can't start with _)")
        if isinstance(node, ast.arg) and node.arg.startswith("_") and node.arg != "_":
            raise Refused(f"the name {node.arg} isn't allowed (names can't start with _)")
        if isinstance(node, (ast.FunctionDef, ast.Lambda)) and getattr(node, "name", "x").startswith("_"):
            raise Refused("function names can't start with _")
    return tree


class Guarded(types.ModuleType):
    """A module as the code sees it: only allowed attributes, and only allowed submodules."""

    def __init__(self, module: types.ModuleType):
        super().__init__(module.__name__)
        object.__setattr__(self, "_m", module)

    def __getattribute__(self, name):
        if name.startswith("_") or not _attr_ok(name):
            raise AttributeError(f"{object.__getattribute__(self, '__name__')}.{name} isn't allowed")
        value = getattr(object.__getattribute__(self, "_m"), name)
        if isinstance(value, types.ModuleType):
            full = value.__name__
            if full not in ALLOWED_MODULES:
                raise AttributeError(f"the module {full} isn't allowed")
            return Guarded(value)
        return value

    def __setattr__(self, name, value):
        raise AttributeError("modules can't be changed")


def _import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
    if level or name not in ALLOWED_MODULES:
        raise ImportError(f"import {name} isn't allowed")
    import importlib
    module = importlib.import_module(name)
    if fromlist:
        return Guarded(module)
    top = name.split(".")[0]  # `import a.b` binds `a`
    return Guarded(importlib.import_module(top))


def _lock_down(cpu_seconds: int) -> None:
    """No network, files or child processes from here on; capped CPU (and memory where enforced)."""
    import socket

    def no_network(*a, **k):
        raise PermissionError("network access isn't allowed")

    class NoSocket(socket.socket):  # a class, so libraries that subclass socket.socket still import
        def __init__(self, *a, **k):
            no_network()
    socket.socket = NoSocket  # type: ignore[assignment,misc]
    socket.create_connection = no_network  # type: ignore[assignment]
    socket.getaddrinfo = no_network  # type: ignore[assignment]
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
        if sys.platform.startswith("linux"):
            resource.setrlimit(resource.RLIMIT_AS, (2 * 1024 ** 3, 2 * 1024 ** 3))
    except (ImportError, ValueError, OSError):
        pass


def _json(x, depth: int = 0):
    """The code's result as JSON. Tables are sent whole (the app trims what the model sees)."""
    import numpy as np
    import pandas as pd

    if depth > 4:
        return str(x)[:200]
    if isinstance(x, pd.Series):
        x = x.to_frame()
    if isinstance(x, pd.DataFrame):
        df = x.head(500).copy()
        if not isinstance(df.index, pd.RangeIndex):
            df = df.reset_index()
        df.columns = [" / ".join(map(str, c)) if isinstance(c, tuple) else str(c) for c in df.columns]
        return {"__table__": json.loads(df.to_json(orient="split", date_format="iso", double_precision=6)),
                "rows": int(len(x))}
    if isinstance(x, dict):
        return {str(k): _json(v, depth + 1) for k, v in list(x.items())[:60]}
    if isinstance(x, (list, tuple, set)):
        return [_json(v, depth + 1) for v in list(x)[:100]]
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating, float)):
        f = float(x)
        return None if math.isnan(f) or math.isinf(f) else round(f, 6)
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (int, str)) or x is None:
        return x if not isinstance(x, str) else x[:2000]
    if isinstance(x, (pd.Timestamp,)) or hasattr(x, "isoformat"):
        return x.isoformat()
    return str(x)[:500]


def raw_rows_problem(result, sources) -> str | None:
    """Why a result can't go back to the model, if it is (or contains) the data's own rows rather than a summary.
    Guards against an honest mistake (`result = tx.head(50)`): the model is meant to see summaries only."""
    import pandas as pd

    tables = [result] if isinstance(result, (pd.DataFrame, pd.Series)) else \
        [v for v in result.values() if isinstance(v, (pd.DataFrame, pd.Series))] if isinstance(result, dict) else []
    for t in tables:
        df = t.to_frame() if isinstance(t, pd.Series) else t
        df = df.reset_index() if not isinstance(df.index, pd.RangeIndex) else df
        cols = [str(c) for c in df.columns]
        if ids := sorted(set(cols) & ID_COLUMNS):
            return (f"the result includes {', '.join(ids)}: return counts, totals or other summaries instead of "
                    "identifiers")
        for src in sources:
            shared = [c for c in df.columns if c in src.columns]
            if len(shared) >= 3 and len(df) >= 5:
                mine = df[shared].drop_duplicates().astype(str)
                theirs = src[shared].drop_duplicates().astype(str)
                hits = len(mine.merge(theirs, on=shared, how="inner"))
                if hits >= max(5, 0.5 * len(mine)):
                    return ("the result is rows of the data itself; aggregate it (group, sum, count, average) so "
                            "only a summary comes back")
    return None


def main() -> None:
    job = pickle.load(sys.stdin.buffer)
    out = sys.stdout
    printed = io.StringIO()

    def capped_print(*args, **kw):
        if printed.tell() < MAX_PRINTED:
            print(*args, file=printed, **{k: v for k, v in kw.items() if k in ("sep", "end")})

    try:
        tree = check(job["code"])
        import numpy as np
        import pandas as pd
        import builtins
        env_builtins = {n: getattr(builtins, n) for n in SAFE_BUILTINS if hasattr(builtins, n)}
        env_builtins.update(print=capped_print, __import__=_import)
        env = {"__builtins__": env_builtins, "pd": Guarded(pd), "np": Guarded(np),
               "tx": job["tx"].copy(), "items": job["items"].copy()}  # the originals stay as they were
        compiled = compile(tree, "<analysis>", "exec")
        _lock_down(job["cpu_seconds"])
        exec(compiled, env)  # noqa: S102 - the point of this process; see the module docstring
        if "result" not in env:
            raise Refused("the code must assign its answer to a variable named `result`")
        if problem := raw_rows_problem(env["result"], (job["tx"], job["items"])):
            raise Refused(problem)
        reply = {"ok": True, "result": _json(env["result"])}
    except Refused as e:
        reply = {"ok": False, "error": f"refused: {e}"}
    except MemoryError:
        reply = {"ok": False, "error": "ran out of memory; work on fewer rows or columns"}
    except Exception as e:  # noqa: BLE001
        reply = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:500]}"}
    reply["printed"] = printed.getvalue()[:MAX_PRINTED]
    out.write(json.dumps(reply, default=str))
    out.flush()


if __name__ == "__main__":
    main()
