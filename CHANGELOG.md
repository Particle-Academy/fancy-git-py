# Changelog

All notable changes to `fancy-git-core` (the Python twin of fancy-git) are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> **Pre-1.0: breaking changes land in MINOR releases.** Read this file before
> upgrading a minor.

## [Unreleased]

## [0.1.1] - 2027-01-01

### Security

- **Hooks set in git config are now off too.** Only hook files were off by default, and
  git 2.54 and newer also take hooks from config.

  **What you must do:** upgrade. If you need such hooks, pass
  `SubprocessRunner(allow_hooks=True)` for repositories you trust. If you have
  git 2.54, move to a newer git: 2.54 may not be able to switch these hooks off. A
  `ProcessRunner` of your own that uses `SubprocessRunner.environment()` gets this too; any
  other must set `hook.<event>.enabled=false` for each hook event itself.
- **`GitRepository.diff()` no longer runs a program that a submodule's config names.** It
  could do so when git was set to show submodule changes in full.

  **What you must do:** upgrade. If you set `diff.submodule` in your git config,
  `diff()` no longer uses it: a submodule always shows as its old and new commit.

### Changed

- **Docs:** `AGENTS.md` lists more of the programs a repository's config can still
  start. Nothing to do.
- **Docs:** the README and `AGENTS.md` say this package is on the Fancy MCP catalog
  server, which it now is. No code changed; nothing to do.

## [0.1.0] - 2026-12-21

First release.

The PyPI name is `fancy-git-core`: PyPI treats `fancy-git` as too similar to the
unrelated `fancygit`. The import is `fancy_git`.

### Added

- **`GitRepository`**: `info`, `status`, `log`, `diff` and `branches`, and the
  mutations `stage`, `unstage`, `commit`, `checkout`, `fetch`, `pull` and `push`,
  each with `propose=True` to return an `OperationProposal` instead of running.
- **`SubprocessRunner`**: an absolute git, a list of arguments and no shell, with
  a configurable timeout (300 seconds) and output limit (64 MiB per stream).
- **`GitError`** with a classified `code`, redacted when it is built, and
  **`redact()`**.
- **Provider contracts**: `GitProvider`, `IssueProvider` and `ProviderRegistry`,
  and `fancy_git.http`, the transport the provider adapters share.
- **`fancy_git.testing`**: `StubProcessRunner`, `FakeTransport` and
  `json_response`.
- **Parity as a test:** 8,096 cases written by running
  `particle-academy/fancy-git`, the fixtures the PHP and Node packages share, and
  a 40-mutation sweep in CI.

### Security

Stricter than the PHP and Node packages, on purpose:

- `diff()` cannot read files outside the repository through `git diff
  --no-index`.
- Hooks, `core.fsmonitor`, diff `textconv`, signature checks and the `fd::`
  transport are off; git never prompts for a password.
- A remote URL carrying a credential is refused.
- `redact()` removes more shapes, and no hostile input makes it slow or makes
  it return the secret.

### Dependencies

- **Runtime:** none.
- **Development:** `pytest`, `ruff` and `mypy`, as in every Python package of the
  kit.
