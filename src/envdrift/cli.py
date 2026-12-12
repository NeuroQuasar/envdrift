"""Command-line interface for envdrift."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .core import Report, build_report, read_dotenv, scan_source

EXIT_OK = 0
EXIT_DRIFT = 1
EXIT_USAGE = 2


def _split(values: list[str] | None) -> tuple[str, ...]:
    out: list[str] = []
    for v in values or []:
        out.extend(p.strip() for p in v.split(",") if p.strip())
    return tuple(out)


def _color(enabled: bool):
    def paint(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if enabled else text
    return paint


def render_text(report: Report, strict: bool, color: bool) -> str:
    c = _color(color)
    lines: list[str] = []
    err = lambda s: c("31", s)  # noqa: E731
    warn = lambda s: c("33", s)  # noqa: E731
    dim = lambda s: c("2", s)  # noqa: E731
    sev = err if strict else warn

    if report.env_file:
        if report.missing_in_env:
            lines.append(err(f"✗ Missing from {report.env_file} (declared in {report.example_file}):"))
            lines += [f"    {k}" for k in report.missing_in_env]
        if report.empty_in_env:
            lines.append(sev(f"! Empty in {report.env_file}:"))
            lines += [f"    {k}" for k in report.empty_in_env]
        if report.extra_in_env:
            lines.append(sev(f"! In {report.env_file} but not documented in {report.example_file}:"))
            lines += [f"    {k}" for k in report.extra_in_env]

    if report.scanned:
        if report.undocumented:
            lines.append(err(f"✗ Used in code but missing from {report.example_file}:"))
            for name, locs in report.undocumented.items():
                more = f" (+{len(locs) - 3} more)" if len(locs) > 3 else ""
                lines.append(f"    {name}  {dim(', '.join(locs[:3]) + more)}")
        if report.unused:
            lines.append(sev(f"! Declared in {report.example_file} but never referenced in code:"))
            lines += [f"    {k}" for k in report.unused]

    if not report.has_errors(strict) and not lines:
        lines.append(c("32", "✓ No env drift detected."))
    elif not report.has_errors(strict):
        lines.append(c("32", "✓ No blocking drift (warnings only; use --strict to fail on them)."))
    return "\n".join(lines)


def render_github(report: Report, strict: bool) -> str:
    """GitHub Actions workflow-command annotations."""
    out: list[str] = []
    level_warn = "error" if strict else "warning"
    ex = report.example_file
    for k in report.missing_in_env:
        out.append(f"::error file={report.env_file},title=envdrift::{k} is declared in {ex} but missing from {report.env_file}")
    for k in report.empty_in_env:
        out.append(f"::{level_warn} file={report.env_file},title=envdrift::{k} is empty in {report.env_file}")
    for k in report.extra_in_env:
        out.append(f"::{level_warn} file={report.env_file},title=envdrift::{k} is set in {report.env_file} but not documented in {ex}")
    for name, locs in report.undocumented.items():
        for loc in locs:
            path, _, line = loc.rpartition(":")
            out.append(f"::error file={path},line={line},title=envdrift::{name} is used here but not documented in {ex}")
    for k in report.unused:
        out.append(f"::{level_warn} file={ex},title=envdrift::{k} is declared but never referenced in code")
    return "\n".join(out)


def write_example(path: Path, keys: list[str]) -> None:
    """Append keys (with empty values) to the example file."""
    if not keys:
        return
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    sep = "" if not existing or existing.endswith("\n") else "\n"
    block = "\n# Added by envdrift\n" + "".join(f"{k}=\n" for k in keys)
    path.write_text(existing + sep + block, encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="envdrift",
        description=(
            "Catch environment-variable drift: compare .env against .env.example "
            "and find env vars your code uses but never documents."
        ),
    )
    p.add_argument("path", nargs="?", default=".", help="project root to check (default: .)")
    p.add_argument("-e", "--example", default=".env.example",
                   help="the committed template file (default: .env.example)")
    p.add_argument("--env", default=None,
                   help="local env file to compare (default: .env if it exists)")
    p.add_argument("--no-env", action="store_true", help="skip the .env comparison")
    p.add_argument("--no-scan", action="store_true", help="skip scanning source code")
    p.add_argument("--ignore", action="append", metavar="VARS",
                   help="comma-separated variable names to ignore (repeatable)")
    p.add_argument("--allow-empty", action="append", metavar="VARS",
                   help="variables that may legitimately be empty in .env")
    p.add_argument("--exclude", action="append", metavar="GLOBS",
                   help="extra paths/globs to skip while scanning (repeatable)")
    p.add_argument("--strict", action="store_true",
                   help="also fail on extra, empty and unused variables")
    p.add_argument("--format", choices=("text", "json", "github"), default=None,
                   help="output format (default: github inside GitHub Actions, else text)")
    p.add_argument("--fix", action="store_true",
                   help="append undocumented variables to the example file with empty values")
    p.add_argument("--no-color", action="store_true", help="disable colored output")
    p.add_argument("-V", "--version", action="version", version=f"envdrift {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.path)
    if not root.is_dir():
        print(f"envdrift: {root} is not a directory", file=sys.stderr)
        return EXIT_USAGE

    example_path = root / args.example
    if not example_path.is_file():
        if not args.fix:
            print(f"envdrift: example file not found: {example_path}\n"
                  f"  Generate one from your code with:  envdrift {args.path} --fix",
                  file=sys.stderr)
            return EXIT_USAGE
        example_path.touch()
    example = read_dotenv(example_path)

    env = None
    env_label = None
    if not args.no_env:
        env_path = root / (args.env or ".env")
        if env_path.is_file():
            env = read_dotenv(env_path)
            env_label = args.env or ".env"
        elif args.env:
            print(f"envdrift: env file not found: {env_path}", file=sys.stderr)
            return EXIT_USAGE

    usages = None
    if not args.no_scan:
        usages = scan_source(root, extra_excludes=_split(args.exclude))

    ignore = frozenset(_split(args.ignore))
    report = build_report(
        example, env, usages,
        example_file=args.example,
        env_file=env_label,
        ignore=ignore,
        allow_empty=frozenset(_split(args.allow_empty)),
    )

    if args.fix:
        to_add = list(report.undocumented) + [k for k in report.extra_in_env if k not in report.undocumented]
        write_example(example_path, to_add)
        if to_add:
            print(f"envdrift: added {len(to_add)} variable(s) to {args.example}: {', '.join(to_add)}")
            report.undocumented = {}
            report.extra_in_env = []

    fmt = args.format or ("github" if os.environ.get("GITHUB_ACTIONS") == "true" else "text")
    if fmt == "json":
        print(json.dumps(report.to_dict(), indent=2))
    elif fmt == "github":
        out = render_github(report, args.strict)
        if out:
            print(out)
        print(render_text(report, args.strict, color=False))
    else:
        use_color = not args.no_color and sys.stdout.isatty() and "NO_COLOR" not in os.environ
        print(render_text(report, args.strict, color=use_color))

    return EXIT_DRIFT if report.has_errors(args.strict) else EXIT_OK


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
