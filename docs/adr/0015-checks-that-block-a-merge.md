# ADR-0015: Three CI checks block a merge to main

Date: 2026-12-20

Issue: #48

## Context

CI ran lint, types and tests, but nothing stopped a merge when they failed. The
security scan only reported, so a critical finding sat in its log unread. No
pull request ran a real cycle: a command that exited 0 and wrote nothing would
have passed.

## Decision

1. **`main` requires three CI jobs.** `quality-gates` (lint, types, tests and
   coverage), `cycle-check` and `trivy` must pass before a merge. Reviews are
   not required, because one person maintains the repository. The owner can
   override a failed check.
2. **A cycle is checked by what it stored.** `monitor check-cycle` exits 1
   unless each provider has usage, cost and a successful probe from the last
   hour. CI starts from an empty database, so only the cycle that just ran can
   pass it. In a lasting database it notices after an hour. Pull requests and the scheduled workflow share one set of steps.
3. **High and critical findings fail the scan.** Trivy checks the packages in
   `uv.lock`, development tools included, the files for secrets, and the
   Dockerfile. `trivy-secret.yaml` adds rules for Anthropic and OpenAI keys,
   which Trivy's own rules mostly miss. An accepted finding
   goes in `.trivyignore.yaml` with a reason and an end date.
4. **The scanner is pinned to a commit.** A tag or branch can be moved to other
   code, which would then run in our CI.
5. **Coverage is reported and has no minimum.**

## Consequences

- A newly published vulnerability can block a pull request that did not cause
  it. The fix is to update the package, or accept the finding for a while.
- `check-cycle` also fails when a provider is down and no probe succeeded in the
  last hour. With the simulator that means a bug. A scheduled run against the
  real providers would report the provider's outage as a failed cycle, so #49
  must decide how that run treats it.
- The pinned scanner gets no updates until someone changes the commit. Its
  vulnerability data is still downloaded on each run.
- The scan does not cover the operating system packages in the built image.
