# PRD: Incremental tests, so a change pays only for what it affects

| | |
|---|---|
| Status | Approved |
| Owner | hungnguyen |
| Reviewers | Engineers of this repo, the owner of the CI workflows (not recorded) |
| Last updated | 2026-12-27 |
| Related | [RFC-014](../rfc/RFC-014-incremental-build-test.md) |

## 1. Overview

The unit tests are now slow enough to hold up work: the "Unit tests" step of CI took 149 s in a run of 2026-12-25 (2961 passed, 154 skipped), and the whole run more than 3 minutes. Every run executes every test, one after another, whatever the change was. On a 10-core arm64 laptop the same suite took 37 s without coverage and 76 s with `make test`, which measures branch coverage. The suite will keep growing with the code, so the wait grows with it.

## 2. Product type and size

- Type: developer tooling (build and test of this repo; no change for Slack users)
- Size: small
- Skipped sections: none

## 3. Goals and non-goals

### Goals

- G1: An engineer waits only for the tests that their change can affect.
- G2: CI reports the test result of a pull request sooner.
- G3: A faster run executes every test that the dependency graph links to a change.

### Non-goals

- Changing how the Docker image is built or published.
- Changing the test code's style, layering or coverage threshold.
- Speeding up lint, which takes a few seconds in CI.
- Sharing results between machines through a remote cache server: revisit if G2 is not met without it.

## 4. Scope

| In this release | Out of this release |
|---|---|
| Unit tests, locally and in CI | Docker image build, deployment, lint |
| Reusing results of tests that a change cannot affect | A remote cache or remote execution service |

## 5. Users

- **Engineer of this repo**: changes a few files and wants to know quickly whether something broke. Today every check costs the whole suite.
- **Pull request reviewer**: waits for a green check before merging.

## 6. User journeys

1. Local change: edit files, run one command, only affected tests run and the rest are reported from earlier results. Failure: a failing test is named with its output, and the command exits non-zero.
2. Pull request: push, CI runs the tests affected by the diff, the check turns green or red. Failure: when the affected tests cannot be told from the diff (settings or lockfile changed, a file deleted) CI runs everything and takes longer.

## 7. Functional requirements

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | One command shall run the tests, executing only those whose code, data files, dependencies or settings changed since their last successful run | Must | G1 | Given a passing full run, when one test file is edited and the command is run again, then only that file is executed |
| FR-2 | A change to a file that a test reads or imports, including a data file, shall make that test run again | Must | G3 | Given a passing full run, when a skill file read by a test is edited, then that test is executed |
| FR-3 | A change to a third-party dependency version or to the test settings shall not reuse results obtained with the old one | Must | G3 | Given a passing run, when a dependency version changes, then the tests that use it are executed |
| FR-4 | CI shall run, for every pull request, the tests affected by its diff: the changed files and everything that depends on them. A push to `master` shall select them the same way, from what the push changed | Must | G2 | Given a pull request that changes one test file, then only that file is run |
| FR-5 | CI shall report the coverage of the tests it ran; coverage of all of `src/` comes from a full local run | Should | G3 | Given a CI run, then its log holds a coverage report |
| FR-6 | `make test` shall keep running the whole suite with plain pytest | Must | G3 | Given no new tool installed, when `make test` runs, then the suite runs as before |
| FR-7 | The versions tests run against shall be the versions the image ships | Must | G3 | Given a version in `uv.lock` that differs from the one the tests use, then CI fails |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Local run after editing one test file | 15 s or less on a 10-core laptop | Wall time of the command |
| NFR-2 | CI test step when one test file changed and earlier results exist | 60 s or less | Step duration in GitHub Actions |
| NFR-3 | CI test step with no earlier results | No more than 2x the 149 s of today | Step duration in GitHub Actions |
| NFR-4 | Secrets and private data | Tests get no credential from the developer's `.env` or shell, and none is stored in a cache | Review of the settings; a test run with `.env` present |

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Median CI test step on pull requests | 149 s (one run, 2026-12-25) | under 75 s | 4 weeks after merge | GitHub Actions step durations |
| Failures found by a full local run that CI had passed | unknown | 0 | ongoing | Reports from engineers |

## 10. Dependencies, rollout and timeline

Depends on the chosen build tool being installable on macOS arm64 and on GitHub's Ubuntu runners, and on the GitHub Actions cache. One pull request; rollback is reverting it.

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| A dependency of a test is not tracked, so a stale pass is reused | M | H | Tests run in a sandbox that holds only tracked files, so a missing one fails instead of passing; `make test` stays | hungnguyen |
| A change to a widely imported module still runs most tests | H | L | Accept: those tests are affected; run them in parallel | hungnguyen |
| Engineers must learn a second tool | M | M | Wrap the common commands in `make` | hungnguyen |

## 12. Decisions

- D1: Start with Pants. Reason: the owner asked for it. Alternatives are compared in the RFC.
- D2: (withdrawn 2026-12-27) A run on `master` executes every test without reuse.
- D3: CI runs only the affected tests, on `master` too. Reason: the owner wants no full runs. Accepted cost: a stale pass or a missed test from an untracked dependency is not caught by CI.

## 13. Open questions and assumptions


## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-25 | First draft | Requested by hungnguyen |
| 2026-12-26 | Approved, with the NFR-1, NFR-2 and success metric targets as proposed | hungnguyen; no other reviewer is recorded |
| 2026-12-26 | Open question on a full run on `master` closed as D2 | hungnguyen, accepting RFC-014 |
| 2026-12-27 | FR-4 and FR-5 changed: pull requests select tests from the diff instead of reusing results over the whole suite | hungnguyen |
| 2026-12-27 | FR-4 wording: `master` selects from what changed since its last successful run, not from the push alone | PR review |
| 2026-12-27 | No full run in CI: FR-4 and FR-5 changed, D2 withdrawn, D3 added | hungnguyen |
| 2026-12-27 | G3 and the second success metric reworded to agree with D3 | Code review |
| 2026-12-27 | FR-4: `master` selects from what the push changed again, not since its last successful run | hungnguyen |
