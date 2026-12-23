# fancy-git

**Headless Git for agents and apps.** Read a repository (`info`, `status`,
`log`, `diff`, `branches`), and change it only through **proposal-first
mutations**: every mutating call can return an `OperationProposal` instead of
running, so an agent proposes and a human confirms. Errors are classified and
**redacted**, and hosted providers (GitHub, GitLab, Bitbucket) sit behind one
normalized contract.

Python twin of `particle-academy/fancy-git` (PHP) and
`@particle-academy/fancy-git` (Node). Standard library only, fully typed, no
framework.

```python
from fancy_git import GitRepository

repo = GitRepository("/path/to/checkout")

repo.status().to_dict()  # branch, upstream, ahead/behind, files
repo.log(limit=10)  # list[Commit]
repo.diff(staged=True).patch

proposal = repo.push("origin", "main", propose=True)
print(proposal.summary)  # "Push to origin"; nothing ran
repo.push("origin", "main")  # runs only when you call it without propose
```

<!-- fancy-agents-note:start -->
> **For agents.** This package is not listed on the Fancy MCP catalog server
> yet. The server, `https://ui.particle.academy/mcp` (streamable HTTP, no API key; MCP id
> `fancy-ui`), lists the released Fancy packages with install commands and
> docs. How an agent installs and uses this package is in [AGENTS.md](https://github.com/Particle-Academy/fancy-git-py/blob/main/AGENTS.md).
<!-- fancy-agents-note:end -->

## Install

```bash
pip install fancy-git-core
```

Python 3.11 or newer and a `git` executable (2.31 or newer). No dependencies.

## What it refuses

`git` runs a program in more places than people expect. This package passes
arguments as a list, never through a shell, and refuses or disables each of
these:

| Route to a program | What happens here |
|---|---|
| A ref, remote or branch beginning with `-` (`--upload-pack=...`) | refused |
| `ext::` and `fd::` remotes, in any letter case | refused, and `protocol.ext.allow=never`, `protocol.fd.allow=never` set |
| A remote URL carrying a credential | refused; use a credential helper |
| Repository hooks | `core.hooksPath=/dev/null` unless `SubprocessRunner(allow_hooks=True)` |
| `core.fsmonitor`, diff `textconv`, `log.showSignature` | switched off |
| A `.bat` / `.cmd` git on Windows | refused: cmd.exe re-parses arguments |
| A relative directory on `PATH` | skipped |
| A password prompt | `GIT_TERMINAL_PROMPT=0`, so git fails instead of waiting |

**Still on**, because Git LFS, signed commits and ordinary logins use them:
`filter.*` drivers (also in `status()` and `diff()`), `gpg.program`,
`core.sshCommand`, `credential.helper`, and a remote's `uploadpack` and
`receivepack`. All of them can name a program in the repository's own config, so
open a repository folder you do not trust only in a sandbox.

The settings travel as `GIT_CONFIG_COUNT` environment variables, so the argument
list is the one the PHP and Node packages send. Every call has a timeout (300
seconds by default) and an output limit (64 MiB per stream by default), both
configurable, and a timeout kills git's whole process tree.

`diff(from_ref, to_ref)` cannot read files outside the repository: the PHP and
Node packages fall into `git diff --no-index` when both refs are paths that are
not in a repository.

## Redaction

`GitError` redacts its message when it is built, so a credential never reaches a
log, a `repr`, a pickle or a traceback. `redact(text)` removes every shape the
PHP and Node packages remove, plus quoted values, JSON members, Atlassian tokens
and URL userinfo in any letter case. Every pattern is linear: hostile text
cannot make it hang, or give up and return the secret.

## Providers

`GitProvider` and `IssueProvider` are the contracts the GitHub, GitLab and
Bitbucket adapters implement (`fancy-git-github`, `fancy-git-gitlab`,
`fancy-git-bitbucket`). `ProviderRegistry` picks the adapter for a remote.
`fancy_git.http` holds the injectable transport the adapters share: https only,
no redirects, a deadline and a response limit.

## Parity

The suite replays 8,096 cases written by running the PHP package (redaction,
error classification, executable lookup and the exact git argument lists), and
the shared fixtures the PHP and Node packages both run. Where they differ, this
one follows PHP. Real git operations are tested in temporary repositories.

MIT.
