# Changelog

## 0.2.0

- **Docker Compose support**: `${VAR}`, `${VAR:-default}`, `${VAR?err}`, `$VAR` and the other interpolation forms
  in `docker-compose*.yml`, `compose*.yaml` and `*.compose.yml` files. `$$` escapes and comments are ignored.
- **Kubernetes support**: `${VAR}` placeholders (envsubst-style) in YAML manifests that have `apiVersion` and `kind`.
- Published to PyPI as [`envdrift-cli`](https://pypi.org/project/envdrift-cli/) (`pip install envdrift-cli`).
- The GitHub Action is named `envdrift-check` for the Marketplace (`uses: NeuroQuasar/envdrift@v0.2.0`).
- Requires Python 3.10+.

## 0.1.0

- First release: compares `.env` to `.env.example`, finds undocumented and unused env vars in source code for
  10 languages, `--fix`, `--strict`, JSON output, GitHub Action with inline annotations, and a pre-commit hook.
