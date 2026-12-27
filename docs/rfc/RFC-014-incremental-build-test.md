# RFC-014: Run tests with Pants and reuse results a change cannot affect

| | |
|---|---|
| Status | Accepted |
| Authors | hungnguyen |
| Reviewers | Engineers of this repo, the owner of the CI workflows (not recorded) |
| Created | 2026-12-25 |
| Review deadline | none set; accepted 2026-12-26 |
| Serves | PRD-010 FR-1 to FR-7, NFR-1 to NFR-4 |
| Depends on | none |
| Supersedes | none |
| Size | Standard |

## 1. Summary

Every change runs the whole test suite, one test after another, and the CI step takes 149 s. We add Pants 2.34 for tests only: it runs each test file in its own sandbox, in parallel, and reuses a file's result until something it depends on changes. The trade-off is a second tool with its own lockfile and `BUILD` files, and a full run with nothing to reuse is no faster than `pytest-xdist` would be.

## 2. Context

- `make test` runs pytest serially with branch coverage. `uv` manages dependencies (`uv.lock`); the Docker image is built from it.
- Measured on a 10-core arm64 laptop, 2026-12-25: pytest without coverage 37 s; `make test` 70 to 76 s. CI "Unit tests" step: 149 s (PRD-010 section 1).
- Code is layered under `src/`, tests mirror it under `tests/`. A few modules read data files by path (skills, character seeds, migrations) and one runs `python -m infra.files.file_text` as a child process.

## 3. Goals and non-goals

### Goals

- A one-file edit reruns only the test files that depend on it.
- CI runs only the test files affected by a pull request's diff, or by what a push to `master` changed.

### Non-goals

- Building the Docker image with Pants: the image build is unchanged and keeps using `uv`.
- Replacing ruff, flake8, sqlfluff or import-linter.
- A remote cache service.

## 4. Proposal

### 4.1 Overview

```
uv.lock ── make pants-lock ──> 3rdparty/python/requirements.txt ──> 3rdparty/python/default.lock
src/BUILD, tests/BUILD ──> Pants dependency graph (from imports, plus the few declared below)
pants test ::  ──> one sandbox per test file, result cached by the content of its inputs
```

### 4.2 How Pants works

Pants is a build tool that knows which files depend on which, and remembers the result of work it has already done. Five ideas cover what this repo uses.

**Targets and `BUILD` files.** A `BUILD` file says which files Pants should know about and what kind they are: `python_sources`, `python_tests`, `python_test_utils`, `resources`, `python_requirements`. One declaration with a glob creates one target per file, so dependencies are tracked file by file although the `BUILD` file is short. A file that no target covers does not exist for Pants.

**Dependency inference.** Pants parses each Python file's imports and links it to the file or package that provides them, using the source roots in `pants.toml` (`src` for `import service...`, `/` for `import tests.support...`). `conftest.py` and `__init__.py` files are linked automatically. Nobody lists imports by hand. What an import statement does not show (a data file opened by path, a module run with `python -m`, a package used without being imported) is declared in a `BUILD` file.

**Sandbox.** Each test file runs in its own process, in a temporary directory that holds only that file's dependencies, with a cleared environment. Third-party packages are a small environment (a PEX file) built from the lockfile with just the packages that file needs.

**Result cache.** Before running a test file, Pants computes a fingerprint of everything that goes into the run: the content of every file in the sandbox, the third-party packages, the pytest arguments and settings, the Python version and the variables passed through. If a successful result for that fingerprint exists, it is reported without running anything. Nothing is decided from timestamps or from git, so reverting an edit finds the earlier result again. Failures are run again the next time.

**Daemon and caches.** A background process (`pantsd`) keeps the dependency graph in memory between commands; its results show as `memoized`. Results also persist on disk in `~/.cache/pants/lmdb_store`, and downloaded packages and environments in `~/.cache/pants/named_caches`.

What `pants test ::` does for each test file:

```mermaid
flowchart TD
    A["pants test ::"] --> B["Read BUILD files and imports:<br/>build the dependency graph"]
    B --> C["For each test file, collect its dependencies"]
    C --> D["Fingerprint: file contents, packages,<br/>pytest settings, Python version"]
    D --> E{"A pass stored for<br/>this fingerprint?"}
    E -- yes --> F["Report it, run nothing"]
    E -- no --> G["Run pytest in a sandbox,<br/>test files in parallel"]
    G -- passed --> H["Store the result"]
    G -- failed --> I["Report the failure,<br/>runs again next time"]
```

### 4.3 How it fits this repo

**What maps to what.**

| In this repo | In Pants |
|---|---|
| `src/**/*.py` (all layers and the three services) | `python_sources` in `src/BUILD` |
| `tests/**/test_*.py` | `python_tests` in `tests/BUILD`, the unit that is run and cached |
| `conftest.py`, `__init__.py`, `tests/support/` | `python_test_utils` |
| `src/resources/skills/`, `src/resources/characters/`, migrations | three `resources` targets |
| `uv.lock` | exported to `requirements.txt`, then locked again for Pants |
| `pyproject.toml` pytest and coverage settings | read by Pants as they are |

**A change, followed through.** `pants dependents src/domain/dataset_sync/configs.py` shows its direct users, `infra/db/datasets.py` and `service/dataset_sync.py`. Following their users too (`--transitive`) reaches 11 test files under `tests/api`, `tests/infra`, `tests/service` and `tests/worker`. After editing that config, `pants test ::` runs those 11 and reports the other 108 from the cache; `make test-incremental` selects only the affected files.

An arrow means "is imported by", so a change travels in the direction of the arrows. Dashed boxes are test files, with their number where one box stands for several.

```mermaid
flowchart LR
    C["domain/dataset_sync/configs.py<br/>(edited)"] --> DB["infra/db/datasets.py"]
    C --> DS["service/dataset_sync.py"]

    DS --> T1(["test_dataset_sync (api, service)<br/>test_dispatch: 3"])
    DB --> T2(["test_datasets: 1"])
    DB --> ACL["infra/clients/access_control_lookups.py"]
    DB --> W["worker/wiring.py"]

    ACL --> T3(["test_access_control_lookups: 1"])
    ACL --> AR["infra/clients/openai_access_review.py<br/>service/access_control: request_review,<br/>submission, ticket_review"]
    AR --> T4(["their tests: 4"])
    W --> T5(["test_tasks, test_seed_characters: 2"])

    classDef test stroke-dasharray: 4 3
    class T1,T2,T3,T4,T5 test
```

**Why layers matter.** The reuse is only as fine as the imports. A module near the bottom that much of the code imports (`shared/configs.py`: 82 test files) reruns most of the suite. A leaf reruns a few. Splitting a large shared module makes runs cheaper; the layer rules already push that way.

**Why per file.** A test file is the smallest unit cached. One edit reruns every test in an affected file, and Pants tracks which files are imported, not which functions are used.

**Declared by hand in this repo.** These are the places to update when the code gains a hidden dependency:

| Declared in | Dependency | Why inference misses it |
|---|---|---|
| `src/BUILD`, `domain/skills/source.py` | the skill files | lists a directory |
| `src/BUILD`, `domain/characters/configs.py` | the character seed files | path built from `__file__` |
| `src/BUILD`, `infra/files/file_parser.py` | `file_text.py` | started with `python -m` |
| `3rdparty/python/BUILD`, on `psycopg` | `psycopg-binary` | loaded by `psycopg`, never imported here |
| `src/BUILD`, the modules that use time zones | `tzdata` | read by `zoneinfo` |
| `tests/BUILD` | skills or migrations, for tests that read them by path | path built from `__file__` |

**Daily use.**

| To do this | Command |
|---|---|
| Test what differs from `origin/master`, with coverage | `make test-incremental` |
| Test against another base, or everything | `make test-incremental CHANGED_SINCE=HEAD`, or `CHANGED_SINCE=` |
| Run one folder or file | `pants test tests/service/dataset_sync::` |
| Pass arguments to pytest | `pants test tests/domain/schedules/test_rules.py -- -v` (a `-k` that selects nothing counts as a failure) |
| Run again although nothing changed | `pants test --force ::` |
| See what a file depends on, or what depends on it | `pants dependencies <file>`, `pants dependents --transitive <file>` |
| Find why one file is linked to another | `pants paths --from=<file> --to=<file>` |
| After changing a third-party dependency | `uv add ...`, then `make pants-lock` |
| Add a new source or test file | nothing: the globs cover it |

Pants replaces only the running of tests. `uv`, the Docker image, `make test`, ruff, flake8, sqlfluff and import-linter work as before.

### 4.4 Components and data flow

- `pants.toml`: Pants version, Python 3.12, source roots `/` and `src`, pytest and coverage taken from the resolve, anonymous telemetry off.
- `src/BUILD`, `tests/BUILD`: one recursive target per kind. Imports are inferred. Declared by hand: the data files (`skills`, `characters`, `migrations` as separate targets), `file_text.py` (run with `-m`) and `tzdata` (used without an import).
- `3rdparty/python/`: `requirements.txt` exported from `uv.lock` and the Pants lockfile generated from it. `uv.lock` stays the only place a version is chosen. `psycopg-binary` is attached to `psycopg` there (used without an import).
- `Makefile`: `test-incremental`, `pants-lock`, `pants-lock-check`. `make test` is unchanged.
- `.github/workflows/ci.yaml`: `pantsbuild/actions/init-pants`, pinned to a commit, restores Pants, the dependency caches and the result cache; then one step, `make test-incremental`, which also checks the lockfile export. A pull request compares with its base branch, so every change in it is selected; a push to `master` compares with the commit before the push (if that cannot be read, everything runs). The checkout fetches the history for this. A newer push to a pull request cancels its run in progress (a rerun waits instead); runs on `master` are never cancelled. The job stops after 20 minutes. A test that fails on `master` is not selected again by a later push that does not affect it. CI has no full run.
- Receiver, worker, scheduler, layers, tables, Redis keys, RQ job paths and the agent's tools: not affected, no application code changes.

The result cache is saved under the commit, and a run restores its own commit's, else that of the latest `master` commit, else the most recent one it may read (the behaviour of `init-pants`). A pull request run saves too, for itself. A job that fails saves no cache. `make pants-lock-check` exports `uv.lock` again with the flags of `make pants-lock` (all groups, no hashes) and compares it with `requirements.txt`.

A pull request selects its tests from the diff (changed files and their transitive dependents), because that is what the owner expects of CI. The trade-off: a dependency Pants was not told about means the pull request does not run that test, and neither does the run on `master`. CI has no full run to catch it; `make test` locally does.

### 4.5 Interfaces and data model

Not affected: no runtime interface or data. The developer interface is `make test-incremental` and `make pants-lock` after a dependency change.

`make test-incremental` first runs `make pants-lock-check`, so a stale export stops it. It then selects the test files affected by the git difference from `CHANGED_SINCE` (default `origin/master`), comparing from the commit where the branch left it, following dependents transitively, and collects coverage. It runs every test file instead when `pyproject.toml`, `pants.toml`, `3rdparty/` or a `BUILD` file differ, a file was deleted or renamed, the base cannot be read, or `CHANGED_SINCE` is empty: change detection is not relied on to tie those to particular tests (not tested). Coverage of a partial run counts only what the selected tests reach, so it is not comparable with the `make test` total. Among the files selected, or among all of them in the fallback, one with a stored pass for the same inputs is not executed again.

### 4.6 Failure behaviour

| Failure | What happens |
|---|---|
| A test depends on a file Pants does not know about | The file is missing from the sandbox, so the test normally fails; declare the dependency in the `BUILD` file. A test that only lists a directory, or tolerates a missing file, could pass on less than it should |
| `uv.lock` changed, export not refreshed | `make pants-lock-check` fails CI with the command to run |
| `requirements.txt` changed, lockfile not regenerated | Pants refuses to run and names the requirement |
| CI cache missing or evicted | Everything runs; slower, same result |
| GitHub or PyPI unreachable with a cold cache | The job fails; re-run it. `make test` still works locally |

## 5. Alternatives considered

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: Pants, tests only | This proposal | Per-file results reused locally and in CI; dependencies inferred from imports; sandbox catches undeclared inputs | Second tool and lockfile; 0.5 GB of local caches; first install downloads Pants | Chosen: the owner asked to start with Pants, and it is the only option here that reuses results |
| B: `pytest-xdist` | Run the same suite on all cores | One dev dependency; measured 19 s without coverage and 50 s with it, faster than A's full run | Still runs everything, so time grows with the suite | Not chosen for this goal; can be added to `make test` independently |
| C: `pytest-testmon` | Select tests from recorded coverage | Small; finer than per file | Its database must be carried between CI runs; data files are not tracked, so FR-2 fails | Misses inputs that are not executed Python |
| D: Do nothing, or only drop coverage locally | | No change | 37 s locally at best, CI unchanged | Does not meet G1 or G2 |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | Tests run in a sandbox with a cleared environment and only declared files, so `.env` and shell credentials do not reach them. No variable is passed through, so the migration tests are always skipped under Pants; run them with pytest and `MIGRATION_TEST_DB_URL` (a cached pass would say nothing about the database anyway). The cached results hold test output of inert fixtures. New supply chain: the Pants launcher and the `init-pants` action (pinned to a commit; it downloads Pants from GitHub) |
| Privacy and compliance | Not affected: no user data. Pants telemetry is disabled |
| Reliability | `make test` remains as a fallback |
| Observability | The CI log lists each test file with its duration |
| Performance and capacity | See the table below. GitHub limits the total cache size per repository, and a result cache is saved per commit, so old ones are evicted |
| Cost | No service cost; CI minutes should fall |
| Compatibility | The Docker image is unchanged; `BUILD` files are excluded from it in `.dockerignore` |

Measured on the laptop with the prototype, 2026-12-25 (no coverage unless said):

| Run | Test files executed (of 119) | Time |
|---|---|---|
| Nothing reused (`--no-local-cache --no-pantsd`, dependencies already downloaded) | 119 | 37 s |
| `--force` | 119 | 23 s |
| With coverage | 119 | 56 s |
| Nothing changed | 0 | under 1 s |
| One test file edited | 1 | under 1 s |
| `domain/dataset_sync/configs.py` edited | 11 | 3 s |
| `shared/configs.py` edited | 82 | 21 s |
| A character seed file edited | 15 | about 2 s |
| First ever run on a machine | all | 13 min downloading Pants over a slow link, once |

Coverage from Pants matched `make test`: 8625 statements, 462 missed, 94%.

## 7. Migration and rollout

### 7.1 What is applied to the repo

In this order, all in one pull request. Each step is checked before the next.

| Step | Change | How to check it |
|---|---|---|
| 1 | `pants.toml`: version, source roots, Python, the resolve, pytest and coverage | `pants --version` prints 2.34.0 |
| 2 | Export `uv.lock` to `3rdparty/python/requirements.txt`, declare it in `3rdparty/python/BUILD`, generate `default.lock` | `make pants-lock` succeeds |
| 3 | `src/BUILD` and `tests/BUILD`, with the hidden dependencies of 4.3 | `pants test ::` passes all 119 files |
| 4 | Compare with plain pytest | `pants test --use-coverage ::` and `make test` report the same totals |
| 5 | `Makefile` targets, `.gitignore`, `.dockerignore`, `CLAUDE.md` | `make lint` and `make test` pass |
| 6 | CI: `init-pants` and `make test-incremental` | the pull request's run is green |

Steps 1 to 5 have been done in the prototype. Step 6 is written and has not run.

### 7.2 Rollout

1. Open the pull request. Its first CI run has nothing to reuse (nothing has run on `master` yet), so it gives the time for AC-5.
2. The first pull request adds the settings, so it runs everything. A later pull request that changes one test file gives the time for AC-4.
3. Record both times in this document. If AC-4 or AC-5 fails, decide before merging whether to keep Pants in CI or only locally.
4. Merge. Tell the engineers about 7.3.

Rollback: revert the pull request; nothing outside the repo changes. The cached results in GitHub Actions expire on their own.

### 7.3 What each engineer does

Using Pants is optional: `make test` keeps working.

1. Install the launcher once: `brew install pantsbuild/tap/pants`, or the binary for your platform from the `scie-pants` releases on GitHub.
2. Run `make test-incremental`. The first run downloads Pants and the dependencies (13 minutes over a slow link in the one measurement) and runs everything.
3. After that, run the same command after each change.

Python 3.12 must be on the `PATH`.

### 7.4 Keeping it working

| When | Do |
|---|---|
| A dependency is added or changed | `uv add ...`, `make pants-lock`, commit `uv.lock` and both files in `3rdparty/python/`. CI fails if the export is stale |
| Two branches conflict in `default.lock` | Do not merge it by hand: resolve `uv.lock`, then `make pants-lock` |
| A test passes under `make test` and fails under Pants | A dependency is not declared: add it to the `BUILD` file (4.3) |
| New code reads a file by path, starts a module with `-m` or uses a package without importing it | Declare it in the `BUILD` file in the same change |
| Upgrading Pants | Change `pants_version` in `pants.toml`, run `make pants-lock` and `pants test ::` |

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | After a passing run, editing one test file executes only that file | PRD-010 FR-1, NFR-1 |
| AC-2 | Editing a skill, character or migration file executes exactly the test files `pants dependents --transitive` lists for it | PRD-010 FR-2 |
| AC-3 | Changing the pytest settings executes every test file; a `requirements.txt` that does not match the lockfile stops the run | PRD-010 FR-3 |
| AC-4 | A pull request run that changes one test file runs only that file and finishes the test step in 60 s or less | PRD-010 FR-4, NFR-2 |
| AC-5 | A CI run with nothing to reuse finishes the test step in under 298 s | PRD-010 NFR-3 |
| AC-6 | A CI run that executes tests reports their coverage, for files under `src/` only | PRD-010 FR-5 |
| AC-7 | `make test` runs the suite without Pants installed | PRD-010 FR-6 |
| AC-8 | With `uv.lock` ahead of the export, the CI check fails | PRD-010 FR-7 |
| AC-9 | A test reading a credential variable set in the shell or `.env` does not see it | PRD-010 NFR-4 |
| AC-10 | A push to `master` runs only the test files affected by what it changed | PRD-010 FR-4 |

Release checklist (needs a person or another machine):

- [ ] First pull request run on GitHub's Linux runner passes (not yet run anywhere but macOS arm64) - owner: hungnguyen
- [ ] AC-4 and AC-5 measured on that PR - owner: hungnguyen

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| A change to a widely imported module still reruns most files (82 of 119 for `shared/configs.py`, which also holds the tool schemas) | risk | hungnguyen | later: splitting it would help |
| NFR-3 assumes a small CI runner does not make per-file processes much slower than one process | risk | hungnguyen | first CI run |
| No CI run executes everything, so a test missed through an untracked dependency stays unnoticed | risk | hungnguyen | first runs on `master` |

## 10. Decision

- Outcome: Accepted
- Date: 2026-12-26
- Approved by: hungnguyen, 2026-12-26. No other reviewer is recorded
- Deciders: hungnguyen
- Rationale: reusing results is what keeps the wait from growing with the suite; Pants was the requested starting point
- Dissent: none
- Changed on 2026-12-27, before merge: pull requests select tests from the diff instead of running `::` with reuse
- Decisions on the open questions: CI runs on `master` but has no full run there (changed 2026-12-27); `pytest-xdist` for `make test` is a separate change
- PRD requirements updated: FR-4 and FR-5, changed on 2026-12-27; PRD-010's open question was closed as decision D2, since withdrawn and replaced by D3

## 11. Implementation notes

A prototype of section 4 was built with this draft, to measure it. It is not merged. PRD-010 was `Approved` and this RFC `Accepted` on 2026-12-26.

Found by a review of the prototype on 2026-12-26 and fixed: CI ran only on pull requests, so a new one had no results to reuse; `make test-incremental` compared with the tip of `origin/master`, so a branch behind it ran everything, and a renamed file did not count as deleted; `psycopg-binary` was declared for one module only, so some tests passed on the machine's own `libpq`.

Found on 2026-12-27 with a partial selection and fixed: `--changed-dependents=transitive` also returns the group target `tests:tests`, so `pants test` ran every test file (the cache hid it, as unaffected files were reported without executing). The selection is now limited to `python_test` targets, and a changed `BUILD` file runs everything. On GitHub's runner the test step took 230 s on the first run of pull request 50 and 2 s on a run of pull request 51.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-25 | First draft with prototype measurements. No cold read by a second reader was done | Requested by hungnguyen |
| 2026-12-26 | Added 4.2 "How Pants works" and 4.3 "How it fits this repo"; later subsections renumbered; section 7 expanded into the steps for applying it; two diagrams added to 4.2 and 4.3; `make test-incremental` now selects by git difference and collects coverage, CI unchanged; the hidden-dependency row in 4.6 now says when a test could still pass | Requested by hungnguyen |
| 2026-12-26 | Accepted. CI also runs on `master`; AC-10 added; review findings fixed | hungnguyen |
| 2026-12-26 | Cold read by an agent given only PRD-010 and this document, after acceptance. Fixed: the migration variable contradicted NFR-4 and is no longer passed through; cache save and restore, the `--force` run, the lock check, and what `test-incremental` reports are now stated. Not changed: the `pants.toml` settings are in the file itself; the CI time targets agree with each other | Planning rules, "Review" |
| 2026-12-27 | Pull requests run the tests affected by the diff (`make test-incremental`); `master` keeps the full runs; PRD-010 FR-4 and FR-5 and AC-4, AC-6, AC-10 changed with it | hungnguyen |
| 2026-12-27 | The selection is in the `Makefile` (a separate script was tried and removed); it selects `python_test` targets only, and a changed `BUILD` file runs everything | Requested by hungnguyen |
| 2026-12-27 | The two `master` test steps merged into one `--force --use-coverage` run; AC-10 changed | Requested by hungnguyen |
| 2026-12-27 | CI runs only affected tests, on `master` too; the full run is removed; AC-6 and AC-10 changed | Requested by hungnguyen |
| 2026-12-27 | `master` compares with its last successful run; the coverage flag that narrowed nothing is removed | Code review |
| 2026-12-27 | `master` takes its base from an earlier commit only (a rerun of an old failed run passed without testing); concurrency and a job timeout added; 4.5 and AC-10 wording corrected | PR review |
| 2026-12-27 | `master` compares with the commit before the push, not with its last successful run; runs on `master` are no longer cancelled | Requested by hungnguyen |
