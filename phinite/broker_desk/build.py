#!/usr/bin/env python3
"""Builds the broker desk tools: one self-contained file per child agent. Usage: python3 phinite/broker_desk/build.py [--check]"""
import ast
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS, OUT = HERE.parent / "tools", HERE.parent / "tools" / "broker_desk"
PARTS = ("open_ticket", "coi_acord", "dec_pages", "exclusions", "loss_runs", "renewal_review", "policy_check", "quote_intake", "mixed_use",
         "client_service", "claims_fnol", "ae_packet")


def _split(text):
    end = ast.parse(text).body[0].end_lineno
    lines = text.splitlines(keepends=True)
    return "".join(lines[:end]), "".join(lines[end:])


def _without_main(name):
    src = (TOOLS / f"{name}.py").read_text(encoding="utf-8")
    line = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "main").lineno
    return _split("".join(src.splitlines(keepends=True)[:line - 1]))[1].rstrip()


def bundle(name):
    doc, rest = _split((HERE / f"{name}.py").read_text(encoding="utf-8"))
    base, parts = re.search(r"^# base: (\w+)\n", rest, re.M), re.search(r"^# parts: (\w+)\n", rest, re.M)
    for m in (base, parts):
        rest = rest.replace(m.group(0), "", 1) if m else rest
    out = doc + _without_main(base.group(1)) + "\n"
    if parts:
        out += (HERE / f"{parts.group(1)}.py").read_text(encoding="utf-8").rstrip() + "\n"
    out += "\n\n# ---- broker desk ----\n" + rest.strip("\n") + "\n"
    if "\ndef main(" not in rest:
        out += (HERE / "_child_main.py").read_text(encoding="utf-8")
    ast.parse(out)
    return out


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    stale = [n for n in PARTS if not (OUT / f"{n}.py").exists() or (OUT / f"{n}.py").read_text(encoding="utf-8") != bundle(n)]
    if "--check" in sys.argv:
        sys.exit(f"out of date, run build.py: {', '.join(stale)}" if stale else 0)
    for n in PARTS:
        (OUT / f"{n}.py").write_text(bundle(n), encoding="utf-8")
    print("built", *PARTS)
