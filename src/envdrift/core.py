"""Core logic: parse dotenv files, scan source code, compute drift."""

from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# dotenv parsing
# ---------------------------------------------------------------------------

_LINE_RE = re.compile(
    r"""^\s*(?:export\s+)?(?P<key>[A-Za-z_][A-Za-z0-9_.\-]*)\s*=\s*(?P<value>.*)$"""
)


def _strip_value(raw: str) -> str:
    raw = raw.strip()
    if not raw:
        return ""
    quote = raw[0]
    if quote in ("'", '"', "`"):
        escaped = False
        end = -1
        for index in range(1, len(raw)):
            char = raw[index]
            if char == "\\" and quote == '"' and not escaped:
                escaped = True
                continue
            if char == quote and not escaped:
                end = index
                break
            escaped = False
        value = raw[1:end] if end != -1 else raw[1:]
        return value
    # unquoted: drop inline comment (" #")
    idx = raw.find(" #")
    if idx != -1:
        raw = raw[:idx]
    return raw.strip()


def parse_dotenv(text: str) -> dict[str, str]:
    """Parse dotenv-formatted text into an ordered dict of key -> value.

    Supports comments, blank lines, ``export`` prefixes, single/double/backtick
    quoting and inline comments on unquoted values. Multi-line quoted values
    are joined until the closing quote.
    """
    result: dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _LINE_RE.match(line)
        if not m:
            continue
        key, value = m.group("key"), m.group("value")
        v = value.strip()
        if v[:1] in ('"', "'", "`") and v.count(v[0]) == 1:
            # multi-line value: consume until a line containing the closing quote
            q = v[0]
            parts = [v]
            while i < len(lines):
                parts.append(lines[i])
                i += 1
                if q in lines[i - 1]:
                    break
            value = "\n".join(parts)
        result[key] = _strip_value(value)
    return result


def read_dotenv(path: Path) -> dict[str, str]:
    return parse_dotenv(path.read_text(encoding="utf-8", errors="replace"))


# ---------------------------------------------------------------------------
# source scanning
# ---------------------------------------------------------------------------

_NAME = r"([A-Z_][A-Z0-9_]*)"

# (file glob patterns, regexes) — each regex captures the variable name in group 1
LANGUAGE_PATTERNS: list[tuple[tuple[str, ...], tuple[re.Pattern[str], ...]]] = [
    (
        ("*.py",),
        (
            re.compile(r"os\.environ\.get\(\s*['\"]" + _NAME + r"['\"]"),
            re.compile(r"os\.environ\[\s*['\"]" + _NAME + r"['\"]\s*\]"),
            re.compile(r"os\.getenv\(\s*['\"]" + _NAME + r"['\"]"),
            re.compile(r"environ\.get\(\s*['\"]" + _NAME + r"['\"]"),
        ),
    ),
    (
        ("*.js", "*.jsx", "*.ts", "*.tsx", "*.mjs", "*.cjs", "*.vue", "*.svelte"),
        (
            re.compile(r"process\.env\." + _NAME + r"\b"),
            re.compile(r"process\.env\[\s*['\"`]" + _NAME + r"['\"`]\s*\]"),
            re.compile(r"import\.meta\.env\." + _NAME + r"\b"),
            re.compile(r"Deno\.env\.get\(\s*['\"]" + _NAME + r"['\"]"),
            re.compile(r"Bun\.env\." + _NAME + r"\b"),
        ),
    ),
    (
        ("*.go",),
        (
            re.compile(r"os\.Getenv\(\s*\"" + _NAME + r"\""),
            re.compile(r"os\.LookupEnv\(\s*\"" + _NAME + r"\""),
        ),
    ),
    (
        ("*.rb", "*.rake"),
        (
            re.compile(r"ENV\[\s*['\"]" + _NAME + r"['\"]\s*\]"),
            re.compile(r"ENV\.fetch\(\s*['\"]" + _NAME + r"['\"]"),
        ),
    ),
    (
        ("*.rs",),
        (
            re.compile(r"env::var(?:_os)?\(\s*\"" + _NAME + r"\""),
            re.compile(r"env!\(\s*\"" + _NAME + r"\""),
        ),
    ),
    (
        ("*.php",),
        (
            re.compile(r"getenv\(\s*['\"]" + _NAME + r"['\"]"),
            re.compile(r"\$_ENV\[\s*['\"]" + _NAME + r"['\"]\s*\]"),
            re.compile(r"\benv\(\s*['\"]" + _NAME + r"['\"]"),
        ),
    ),
    (
        ("*.java", "*.kt", "*.scala"),
        (re.compile(r"System\.getenv\(\s*\"" + _NAME + r"\""),),
    ),
    (
        ("*.cs",),
        (re.compile(r"Environment\.GetEnvironmentVariable\(\s*\"" + _NAME + r"\""),),
    ),
    (
        ("*.ex", "*.exs"),
        (
            re.compile(r"System\.get_env\(\s*\"" + _NAME + r"\""),
            re.compile(r"System\.fetch_env!?\(\s*\"" + _NAME + r"\""),
        ),
    ),
]

DEFAULT_EXCLUDES = (
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "dist",
    "build",
    "target",
    "vendor",
    ".next",
    ".nuxt",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "coverage",
)

# Variables provided by the runtime / platform; never expected in .env.example
DEFAULT_IGNORED_VARS = frozenset(
    {
        "HOME", "PATH", "USER", "PWD", "SHELL", "LANG", "TERM", "TMPDIR", "TZ",
        "CI", "NODE_ENV", "DEBUG", "HOSTNAME", "PORT",
        "GITHUB_ACTIONS", "GITHUB_TOKEN", "GITHUB_SHA", "GITHUB_REF",
        "GITHUB_REPOSITORY", "GITHUB_WORKSPACE", "GITHUB_OUTPUT", "GITHUB_ENV",
        "RUNNER_OS", "VERCEL", "VERCEL_ENV", "VERCEL_URL", "NETLIFY",
        "MODE", "DEV", "PROD", "SSR", "BASE_URL",  # Vite built-ins
    }
)


@dataclass
class Usage:
    name: str
    locations: list[str] = field(default_factory=list)


# ---- config files: Docker Compose and Kubernetes ---------------------------

# ${VAR}, ${VAR:-default}, ${VAR-default}, ${VAR:?err}, ${VAR?err}, ${VAR:+alt}
# ("$$" is Compose's escape for a literal "$", so it is skipped.)
_BRACED = re.compile(r"(?<!\$)\$\{" + _NAME + r"(?:[:?+\-][^}]*)?\}")
# bare $VAR (Compose only; uppercase names keep false positives low)
_BARE = re.compile(r"(?<!\$)\$" + _NAME + r"\b")

COMPOSE_GLOBS = (
    "docker-compose*.yml", "docker-compose*.yaml",
    "compose*.yml", "compose*.yaml",
    "*.compose.yml", "*.compose.yaml",
)
YAML_GLOBS = ("*.yml", "*.yaml")

_K8S_API = re.compile(r"^\s*apiVersion:\s*\S", re.MULTILINE)
_K8S_KIND = re.compile(r"^\s*kind:\s*\S", re.MULTILINE)


def is_kubernetes_manifest(text: str) -> bool:
    """True if YAML text looks like a Kubernetes manifest (has apiVersion + kind)."""
    return bool(_K8S_API.search(text) and _K8S_KIND.search(text))


def _matches(filename: str, globs: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(filename, g) for g in globs)


def _is_candidate(filename: str) -> bool:
    return _matches(filename, YAML_GLOBS) or any(
        _matches(filename, globs) for globs, _ in LANGUAGE_PATTERNS
    )


def _patterns_for(filename: str, text: str = "") -> tuple[tuple[re.Pattern[str], ...], bool]:
    """Return (patterns, skip_hash_comments) for a file."""
    if _matches(filename, COMPOSE_GLOBS):
        return (_BRACED, _BARE), True
    if _matches(filename, YAML_GLOBS):
        # Kubernetes manifests rendered with envsubst / kustomize-style ${VAR} placeholders
        return ((_BRACED,), True) if is_kubernetes_manifest(text) else ((), True)
    out: list[re.Pattern[str]] = []
    for globs, regexes in LANGUAGE_PATTERNS:
        if _matches(filename, globs):
            out.extend(regexes)
    return tuple(out), False


def scan_source(
    root: Path,
    excludes: tuple[str, ...] = DEFAULT_EXCLUDES,
    extra_excludes: tuple[str, ...] = (),
    max_file_bytes: int = 1_000_000,
) -> dict[str, Usage]:
    """Walk ``root`` and collect env var names referenced in source code."""
    all_excludes = set(excludes) | set(extra_excludes)
    found: dict[str, Usage] = {}
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in all_excludes
            and not any(
                fnmatch.fnmatch(os.path.normpath(os.path.join(rel_dir, d)), pat)
                for pat in all_excludes
            )
        )
        for fname in sorted(filenames):
            if not _is_candidate(fname):
                continue
            fpath = Path(dirpath) / fname
            rel = os.path.relpath(fpath, root)
            if any(fnmatch.fnmatch(rel, pat) for pat in extra_excludes):
                continue
            try:
                if fpath.stat().st_size > max_file_bytes:
                    continue
                text = fpath.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            patterns, skip_comments = _patterns_for(fname, text)
            if not patterns:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if skip_comments and line.lstrip().startswith("#"):
                    continue
                for rx in patterns:
                    for m in rx.finditer(line):
                        name = m.group(1)
                        usage = found.setdefault(name, Usage(name))
                        usage.locations.append(f"{rel.replace(os.sep, '/')}:{lineno}")
    return found


# ---------------------------------------------------------------------------
# drift report
# ---------------------------------------------------------------------------


@dataclass
class Report:
    example_file: str
    env_file: str | None
    missing_in_env: list[str] = field(default_factory=list)
    extra_in_env: list[str] = field(default_factory=list)
    empty_in_env: list[str] = field(default_factory=list)
    undocumented: dict[str, list[str]] = field(default_factory=dict)
    unused: list[str] = field(default_factory=list)
    scanned: bool = False

    def has_errors(self, strict: bool = False) -> bool:
        errors = bool(self.missing_in_env or self.undocumented)
        if strict:
            errors = errors or bool(self.extra_in_env or self.empty_in_env or self.unused)
        return errors

    def to_dict(self) -> dict:
        return {
            "example_file": self.example_file,
            "env_file": self.env_file,
            "missing_in_env": self.missing_in_env,
            "extra_in_env": self.extra_in_env,
            "empty_in_env": self.empty_in_env,
            "undocumented": self.undocumented,
            "unused": self.unused,
            "scanned": self.scanned,
        }


def build_report(
    example: dict[str, str],
    env: dict[str, str] | None,
    usages: dict[str, Usage] | None,
    example_file: str,
    env_file: str | None,
    ignore: frozenset[str] = frozenset(),
    allow_empty: frozenset[str] = frozenset(),
) -> Report:
    report = Report(example_file=example_file, env_file=env_file)
    example_keys = set(example)

    if env is not None:
        env_keys = set(env)
        report.missing_in_env = sorted(example_keys - env_keys - ignore)
        report.extra_in_env = sorted(env_keys - example_keys - ignore)
        report.empty_in_env = sorted(
            k for k in example_keys & env_keys
            if env[k] == "" and k not in allow_empty and k not in ignore
        )

    if usages is not None:
        report.scanned = True
        skip = ignore | DEFAULT_IGNORED_VARS
        report.undocumented = {
            name: u.locations
            for name, u in sorted(usages.items())
            if name not in example_keys and name not in skip
        }
        report.unused = sorted(k for k in example_keys - set(usages) if k not in ignore)

    return report
