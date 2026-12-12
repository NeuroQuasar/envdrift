# envdrift

[![CI](https://github.com/NeuroQuasar/envdrift/actions/workflows/ci.yml/badge.svg)](https://github.com/NeuroQuasar/envdrift/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/envdrift-cli)](https://pypi.org/project/envdrift-cli/)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)
![License](https://img.shields.io/badge/license-MIT-green)

**Catch environment-variable drift before it breaks a deploy.**

Someone adds `process.env.STRIPE_KEY` to the code, forgets to add it to `.env.example`,
and the next person to clone the repo, or the production deploy, fails at runtime.
`envdrift` stops that by checking three things:

| Check | Meaning | Fails by default |
|---|---|---|
| **Undocumented** | Used in code but missing from `.env.example` | ✅ |
| **Missing** | Declared in `.env.example` but missing from your local `.env` | ✅ |
| **Empty** | Present in `.env` with no value | `--strict` |
| **Extra** | In `.env` but not documented in `.env.example` | `--strict` |
| **Unused** | Declared in `.env.example` but never referenced in code | `--strict` |

It's a single Python package with **zero dependencies** that scans code in **Python, JavaScript/TypeScript (incl. Vite,
Deno, Bun), Go, Ruby, Rust, PHP, Java/Kotlin, C# and Elixir**, plus **Docker Compose files and Kubernetes
manifests**.

```text
$ envdrift
✗ Missing from .env (declared in .env.example):
    OLD_FLAG
! Empty in .env:
    STRIPE_KEY
✗ Used in code but missing from .env.example:
    REDIS_URL  src/cache.ts:1
! Declared in .env.example but never referenced in code:
    OLD_FLAG
```

## Install

```bash
pip install envdrift-cli      # installs the `envdrift` command
# or
pipx install envdrift-cli
```

> The PyPI package is `envdrift-cli`; the unrelated `envdrift` package on PyPI is a different project.

## Usage

```bash
envdrift                    # check the current directory
envdrift path/to/project    # check another directory
envdrift --fix              # create/update .env.example from what your code uses
envdrift --strict           # also fail on empty, extra and unused vars
envdrift --format json      # machine-readable output
envdrift --ignore FOO,BAR   # ignore specific variables
envdrift --exclude "scripts/*,legacy"   # skip paths while scanning
envdrift --no-scan          # only compare .env against .env.example
envdrift --no-env           # only scan code (what CI does)
envdrift --example .env.sample --env .env.local
```

Exit codes: `0` clean · `1` drift found · `2` usage error (e.g. no example file).

Common platform variables (`HOME`, `PATH`, `NODE_ENV`, `CI`, `PORT`, `GITHUB_*`, Vite's `MODE`/`DEV`/`PROD`, …)
are never reported as undocumented.

### Bootstrapping a project with no `.env.example`

```bash
envdrift --fix
```

This scans your code and writes every variable it finds to `.env.example` with an empty value.
**Values are never copied over from `.env`**, so secrets can't leak into the template.

## GitHub Action

Listed on the GitHub Marketplace as **envdrift-check**.

Add this to `.github/workflows/envdrift.yml`. Problems appear as inline annotations on the PR, pointing at
the exact line that uses an undocumented variable.

```yaml
name: envdrift
on: [pull_request]
jobs:
  envdrift:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: NeuroQuasar/envdrift@v0.2.0
        with:
          # all optional
          example: .env.example
          ignore: SOME_VAR_SET_BY_PLATFORM
          exclude: "scripts/*"
          strict: false
```

## pre-commit

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/NeuroQuasar/envdrift
    rev: v0.2.0
    hooks:
      - id: envdrift
```

## How detection works

`envdrift` uses targeted regular expressions for each language's standard env-access idioms, for example:

| Language | Detected |
|---|---|
| Python | `os.environ["X"]`, `os.environ.get("X")`, `os.getenv("X")` |
| JS / TS | `process.env.X`, `process.env["X"]`, `import.meta.env.X`, `Deno.env.get("X")`, `Bun.env.X` |
| Go | `os.Getenv("X")`, `os.LookupEnv("X")` |
| Ruby | `ENV["X"]`, `ENV.fetch("X")` |
| Rust | `env::var("X")`, `env::var_os("X")`, `env!("X")` |
| PHP | `getenv("X")`, `$_ENV["X"]`, `env("X")` |
| Java / Kotlin / Scala | `System.getenv("X")` |
| C# | `Environment.GetEnvironmentVariable("X")` |
| Elixir | `System.get_env("X")`, `System.fetch_env!("X")` |
| Docker Compose | `${X}`, `${X:-default}`, `${X-default}`, `${X:?error}`, `${X:+alt}`, `$X` (in `docker-compose*.yml`, `compose*.yaml`, `*.compose.yml`) |
| Kubernetes | `${X}` placeholders (for `envsubst` and similar), in any `.yml`/`.yaml` that has `apiVersion:` and `kind:` |

In YAML files, `$$X` (Compose's escape for a literal `$`), commented-out lines and Kubernetes' own
`$(X)` container-variable references are ignored. Other YAML files (CI workflows, app config) aren't scanned.

Dynamic lookups (`process.env[name]`) can't be resolved statically and are skipped. Only `UPPER_SNAKE_CASE`
names are matched, which keeps false positives low. `node_modules`, virtualenvs, `dist`, `build`, `vendor` and
similar folders are skipped automatically.

## Development

```bash
pip install -e . pytest
pytest
```

## License

MIT
