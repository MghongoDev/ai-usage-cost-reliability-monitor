# Fix a failing CI check

Three checks must pass before a pull request can merge to `main`. This guide
shows how to reproduce each one and what to do about it. ADR-0015 explains why
they block.

Start with the log: `gh pr checks` lists the checks, and
`gh run view --log-failed` prints the step that failed.

## quality-gates

This runs lint, type checks and the tests. The tests need a migrated database:

```bash
make up
make migrate
make lint
make typecheck
make coverage
```

The tests empty tables in the database they use. If you want to keep your local
data, point `DATABASE_URL` at another database first.

`make coverage` runs the tests and prints the coverage table. There is no
minimum.

## cycle-check

This runs one cycle against the simulator, then `monitor check-cycle`. To run
the same steps over a week of data:

```bash
make demo
make check-cycle
```

`check-cycle` names what is missing:

```text
[check-cycle] openai: no cost rows in the last hour
```

- `no usage rows` or `no cost rows`: `collect` stored nothing for that provider.
  Read the output of `make collect`.
- `no successful probe`: every probe in the last hour failed or was not sent.
  See [Debug a probe](debug-a-probe.md).

When the simulator is at fault, its log is attached to the run as
`simulator-log`.

## trivy

The log names the package, the finding and the first fixed version. Update the
package and commit `uv.lock`:

```bash
uv lock --upgrade-package certifi
```

When there is no fix yet, or the finding does not affect the monitor, accept it
in `.trivyignore.yaml`:

```yaml
vulnerabilities:
  - id: CVE-2026-00000
    statement: Only affects the package's server, which the monitor does not run.
    expired_at: 2027-01-31
```

`statement` and `expired_at` are required, and a test checks them. After that
date the scan fails again, so the finding gets another look.

For a Dockerfile finding, change the Dockerfile as the linked page says, or
accept the finding under `misconfigurations` in the same file.

If Trivy found a secret, replace the key at its provider first. Removing it
from the files does not remove it from the git history.
