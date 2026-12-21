# Contributing to fancy-git (Python)

Notes for anyone, human or agent, working ON this package's code. How to USE the
package is in [AGENTS.md](./AGENTS.md); what it is, is in [README.md](./README.md).
`CLAUDE.md` is a symlink to this file, so Claude Code reads these notes when it
works in this repo.

The Python twin of `particle-academy/fancy-git` (PHP, the reference) and
`@particle-academy/fancy-git` (Node). Process rules live in the envelope's
`RULES.md` and are not repeated here.

## Where things are

- `src/fancy_git/repository.py`: `GitRepository`, the argument lists and the
  output parsers.
- `process.py`: `SubprocessRunner`, the only place a process starts, and the
  `GIT_CONFIG_COUNT` settings every git call carries.
- `executable.py`: the `PATH` walk (absolute entries only, `PATHEXT`, no batch
  files).
- `errors.py`: `GitError`, classification and `redact()`.
- `provider.py`: the provider contracts. `http.py`: the transport and helpers
  the adapters share. `testing.py`: stubs for consumers' tests and ours.
- `_php.py`: `trim()`, `strtolower()` and PHP truthiness, for the places they
  reach the output.
- `scripts/generate_fixtures.php` writes `tests/fixtures/php-reference.json`.

## Invariants a change must keep

- **PHP is the reference.** Where the Node twin disagrees, follow PHP.
  `test_php_reference.py` compares the exact argument lists, redactions and
  classifications.
- **Never write an expected value of `php-reference.json` by hand or from this
  port.** Add the input to the generator, run it, and commit both files:

  ```bash
  php scripts/generate_fixtures.php ../fancy-git-php
  ```

  The file records the PHP commit it came from. Update `EXPECTED_COUNTS` too.
- **Every argument list stays PHP's.** A setting git must always have goes in
  `SubprocessRunner.environment()`, not in argv. The two exceptions are in
  `diff()`, and the tests strip exactly those two before comparing.
- **No shell, ever.** No `shell=True`, no string command, no `os.system`, no
  batch file. `test_no_shell_is_ever_used` reads the source.
- **Every value that reaches git from a caller is checked by
  `_refuse_option()`**, and every remote by `_refuse_unsafe_remote()`.
- **Raise outside `except` blocks** where the handled exception holds a
  credential or the arguments, so nothing is chained into `__context__`.
- **Every redaction pattern is linear.** The hostile tests feed 800 KB inputs
  with a time limit. PHP's assignment rule backtracks, and PCRE then gives up and
  PHP returns the message unredacted: never port a pattern without timing it.
- **`tests/fixtures/executable-lookup-cases.json` and `redaction-cases.json` are
  identical in the PHP, Node and Python packages.** The SHA-256 of each is pinned
  in `test_shared_fixtures.py`.
- **Zero runtime dependencies**, proven by a CI job.

## Where this port leaves PHP, on purpose

- `diff()` adds `--no-textconv` and `--date-order`. The second makes the implicit
  `git diff --no-index` mode fail, which in PHP and Node reads any file outside
  the repository when both refs are paths.
- Hooks, `core.fsmonitor`, `log.showSignature` and the `fd::` transport are
  switched off, and `GIT_TERMINAL_PROMPT=0` is set, through the environment.
- A remote carrying a credential is refused. PHP and Node run it and echo it in
  the proposal.
- `redact()` removes more: quoted values, JSON and Python-repr members, digest
  style schemes, Atlassian tokens and URL userinfo in any case, up to the last
  `@`. `test_redaction_only_ever_adds_to_what_php_removes` pins the 23 generated
  cases where the result differs.
- Timeouts and output limits are configurable, and a timeout kills git's
  process tree.
- `commit()` exists, as in Node; PHP has none.

`tests/test_hostile.py` and `tests/test_real_git.py` cover them.

## Testing

```bash
python -m venv .venv && .venv/Scripts/python -m pip install -e . --group dev
pytest
python tests/sabotage.py    # 40 mutations, every one must be caught
ruff check . && ruff format --check . && mypy
```

Real git runs only in temporary repositories the tests create, with global and
system config switched off. There is no git table in fancy-conformance, which is
why the fixtures are generated here.

## Changelog

Update `CHANGELOG.md` in the same commit as the change.
