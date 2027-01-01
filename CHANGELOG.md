# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
This file starts with the changes of December 2026; earlier history is in the
git log.

## [Unreleased]

### Changed
- **Dependency updates (2026-12-31):** APScheduler 3.11.4, cryptography 51.0.1 (fixes two Fernet regressions from 51.0.0) and ruff 0.17.8 from Dependabot, with `uv.lock` refreshed. No code changes; lint and tests pass.

### Added
- **Helm chart (2027-01-01):** `charts/4texecutive/` deploys 4tExecutive with one `helm install`, using the same objects, names and settings as the GKE Terraform in gatecrest-labs/terraform-scripts (deploy with one or the other). Secrets stay in a Kubernetes Secret you create, the data disk is kept on `helm uninstall`, and the ingress is off by default (use `kubectl port-forward`). A new CI workflow, `helm.yml`, lints and renders the chart.
- **chkHealth and f5Health sources:** the board now polls two more source
  systems through their `GET /external/api/executive/summary` feeds.
  `chkhealth` (Check Point) adds seven widgets: gateway SIC trust, gateway
  count, pending installs, total rules, domain count, Gaia versions and Rule
  Hygiene findings (the findings widget joins the default layout once a
  source reports hygiene data). `f5health` (F5 BIG-IP) adds nine: device
  availability, device count, devices by health level, virtual servers down,
  pool members down, certificate expiry bands, devices with matching
  advisories, HA and sync issues, and TMOS versions. Both feed the board's
  domains and freshness checks, and chkHealth's management servers join the
  Infrastructure card. See `docs/integrations.md`.
- Catalog entries can read a number nested inside an object with
  `value_key` (a dotted path), so a widget shows that one value.
- `seed_demo_data.py` adds a demo chkHealth source and a demo f5Health source.

### Security
- **Shared security checks:** `.github/workflows/security-checks.yml` runs the Gatecrest Labs shared security workflow (kept in `gatecrest-labs/.github`) on every pull request, on pushes to `main` and `development`, and every Monday: CodeQL for Python, JavaScript and the workflow files, a gitleaks secret scan, and dependency review on pull requests. The checks warn instead of failing for now.
- **Code-scanning fixes (CodeQL):**
  - Preference cookies (theme, Trend Board `domain_filter`, `source_filter`,
    `adom_filter`, `sparkline`, and the scorecard's `adom_filter`) now store
    only the app's own allow-listed value, never the raw query or form text.
    A filter value the app doesn't recognise clears its cookie instead of
    being saved. The cookies are now `HttpOnly` (only the server reads them)
    and `Secure` whenever the session cookie is (`COOKIE_SECURE`).
  - The theme toggle's `next` redirect also refuses backslash forms such as
    `/\evil.example` and control characters, and is rebuilt as a path on
    this site; anything else goes to `/`.
  - Admin -> Reports brief downloads check the stored week key against the
    `YYYY-Www` format the app writes and keep the file inside
    `generated/briefs/` before serving it.
  - `POST /dashboard/layout` no longer echoes exception text: an unknown
    widget type gets a fixed message, other save errors are logged.
  - `seed_demo_data.py` no longer prints the demo password; it's in
    `docs/setup.md` and the README.
  - The CI workflow runs with a read-only `GITHUB_TOKEN`
    (`permissions: contents: read`).
