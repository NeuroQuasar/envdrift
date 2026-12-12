import json
import textwrap
from pathlib import Path

import pytest

from envdrift.cli import main
from envdrift.core import build_report, parse_dotenv, scan_source


# --------------------------------------------------------------------- parsing

def test_parse_basic_and_comments():
    text = textwrap.dedent(
        """
        # comment
        A=1
        export B = two
        C="quoted # not a comment"
        D='single'
        E=value # inline comment
        F=
        not a valid line
        """
    )
    assert parse_dotenv(text) == {
        "A": "1",
        "B": "two",
        "C": "quoted # not a comment",
        "D": "single",
        "E": "value",
        "F": "",
    }


def test_parse_multiline():
    text = 'KEY="line1\nline2"\nNEXT=1\n'
    assert parse_dotenv(text) == {"KEY": "line1\nline2", "NEXT": "1"}


def test_parse_escaped_quote():
    assert parse_dotenv(r'A="say \"hi\""') == {"A": r'say \"hi\"'}


# -------------------------------------------------------------------- scanning

@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "app.py").write_text(
        "import os\n"
        "db = os.environ['DATABASE_URL']\n"
        "key = os.getenv('API_KEY', '')\n"
        "x = os.environ.get(\"SENTRY_DSN\")\n"
    )
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.ts").write_text(
        "const a = process.env.STRIPE_SECRET;\n"
        "const b = import.meta.env.VITE_API_URL;\n"
        "const c = process.env['REDIS_URL'];\n"
        "const n = process.env.NODE_ENV;\n"
    )
    (tmp_path / "main.go").write_text('v := os.Getenv("GO_VAR")\n')
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.js").write_text("process.env.SHOULD_BE_IGNORED\n")
    return tmp_path


def test_scan_finds_vars_across_languages(project: Path):
    found = scan_source(project)
    assert set(found) == {
        "DATABASE_URL", "API_KEY", "SENTRY_DSN", "STRIPE_SECRET",
        "VITE_API_URL", "REDIS_URL", "NODE_ENV", "GO_VAR",
    }
    assert found["STRIPE_SECRET"].locations == ["web/index.ts:1"]


def test_scan_exclude(project: Path):
    found = scan_source(project, extra_excludes=("web",))
    assert "STRIPE_SECRET" not in found
    assert "DATABASE_URL" in found


# ---------------------------------------------------------------------- report

def test_report_buckets():
    example = {"A": "", "B": "", "UNUSED": ""}
    env = {"A": "1", "B": "", "EXTRA": "x"}
    from envdrift.core import Usage
    usages = {"A": Usage("A", ["f:1"]), "B": Usage("B", ["f:2"]), "NEW": Usage("NEW", ["f:3"]),
              "HOME": Usage("HOME", ["f:4"])}
    r = build_report(example, env, usages, ".env.example", ".env")
    assert r.missing_in_env == ["UNUSED"]
    assert r.extra_in_env == ["EXTRA"]
    assert r.empty_in_env == ["B"]
    assert r.undocumented == {"NEW": ["f:3"]}  # HOME is a built-in, ignored
    assert r.unused == ["UNUSED"]
    assert r.has_errors()


def test_report_strict_vs_lenient():
    r = build_report({"A": ""}, {"A": "1", "X": "1"}, None, "e", ".env")
    assert not r.has_errors(strict=False)
    assert r.has_errors(strict=True)


# ------------------------------------------------------------------------- CLI

def _write(root: Path, name: str, body: str) -> None:
    (root / name).write_text(textwrap.dedent(body))


def test_cli_clean(project: Path, capsys):
    _write(project, ".env.example", """
        DATABASE_URL=
        API_KEY=
        SENTRY_DSN=
        STRIPE_SECRET=
        VITE_API_URL=
        REDIS_URL=
        GO_VAR=
    """)
    assert main([str(project), "--no-color", "--format", "text"]) == 0
    assert "No env drift" in capsys.readouterr().out


def test_cli_detects_undocumented(project: Path, capsys):
    _write(project, ".env.example", "DATABASE_URL=\n")
    code = main([str(project), "--format", "json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert "STRIPE_SECRET" in data["undocumented"]
    assert "NODE_ENV" not in data["undocumented"]


def test_cli_missing_in_env(project: Path, capsys):
    _write(project, ".env.example", "DATABASE_URL=\nAPI_KEY=\n")
    _write(project, ".env", "DATABASE_URL=postgres://\n")
    code = main([str(project), "--no-scan", "--format", "json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert data["missing_in_env"] == ["API_KEY"]


def test_cli_ignore(project: Path, capsys):
    _write(project, ".env.example", "DATABASE_URL=\n")
    code = main([str(project), "--format", "json",
                 "--ignore", "API_KEY,SENTRY_DSN,STRIPE_SECRET",
                 "--ignore", "VITE_API_URL,REDIS_URL,GO_VAR"])
    assert code == 0, capsys.readouterr().out


def test_cli_fix_creates_and_fills_example(project: Path, capsys):
    code = main([str(project), "--fix", "--format", "text", "--no-color"])
    assert code == 0
    example = parse_dotenv((project / ".env.example").read_text())
    assert {"DATABASE_URL", "STRIPE_SECRET", "GO_VAR"} <= set(example)
    assert all(v == "" for v in example.values())
    # second run is clean
    assert main([str(project), "--format", "text", "--no-color"]) == 0


def test_cli_missing_example_is_usage_error(tmp_path: Path, capsys):
    assert main([str(tmp_path)]) == 2


def test_cli_github_annotations(project: Path, capsys):
    _write(project, ".env.example", "DATABASE_URL=\n")
    main([str(project), "--format", "github"])
    out = capsys.readouterr().out
    assert "::error file=web/index.ts,line=1,title=envdrift::STRIPE_SECRET" in out
