#!/usr/bin/env python3
"""Builds the CSR Desk 2.0 tools: one self-contained file per Phinite tool. Usage: python3 phinite/desk2/build.py [--check]"""
import ast
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "tools"
PARTS = ("csr1_documents", "csr2_renewals", "csr3_new_business", "csr4_client_service", "ae_desk")


def _split(text):
    """(docstring block, the rest)"""
    end = ast.parse(text).body[0].end_lineno
    lines = text.splitlines(keepends=True)
    return "".join(lines[:end]), "".join(lines[end:])


def bundle(name):
    doc, rest = _split((HERE / f"{name}.py").read_text(encoding="utf-8"))
    base = re.search(r"^# base: (\w+)\n", rest, re.M)
    rest, out = rest.replace(base.group(0), "", 1), doc
    if base.group(1) != "none":
        src = (TOOLS / f"{base.group(1)}.py").read_text(encoding="utf-8")
        main = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "main")
        body = _split("".join(src.splitlines(keepends=True)[:main.lineno - 1]))[1]
        out += body.rstrip() + f"\n\n\n# ---- added for CSR Desk 2.0 ----\n"
    out += rest.rstrip() + "\n"
    if name != "ae_desk":
        out += (HERE / "_desk_main.py").read_text(encoding="utf-8")
    ast.parse(out)
    return out


if __name__ == "__main__":
    stale = [n for n in PARTS if not (TOOLS / f"{n}.py").exists() or (TOOLS / f"{n}.py").read_text(encoding="utf-8") != bundle(n)]
    if "--check" in sys.argv:
        sys.exit(f"out of date, run build.py: {', '.join(stale)}" if stale else 0)
    for n in PARTS:
        (TOOLS / f"{n}.py").write_text(bundle(n), encoding="utf-8")
    print("built", *PARTS)
