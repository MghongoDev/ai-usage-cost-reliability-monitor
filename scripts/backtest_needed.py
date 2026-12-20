"""Say whether a pull request can change the backtest table (#46, ADR-0016).

Reads changed paths, one per line, and prints `needed=true` or `needed=false`
for GITHUB_OUTPUT. The full backtest takes about 40 minutes in CI, so it runs
only when the code, the data it reads, or the table itself changed.
"""

import re
import sys

TABLE_INPUTS = re.compile(
    r"^(src/|migrations/|alembic\.ini$|pyproject\.toml$|uv\.lock$|rules\.yaml$"
    r"|scenarios\.yaml$|backtest\.yaml$|budgets\.yaml$|docs/alert-eval\.md$"
    r"|\.github/workflows/ci\.yml$|Makefile$|scripts/backtest_needed\.py$)"
)


def main() -> None:
    needed = any(TABLE_INPUTS.match(line.strip()) for line in sys.stdin)
    print(f"needed={'true' if needed else 'false'}")


if __name__ == "__main__":
    main()
