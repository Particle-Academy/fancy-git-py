"""Mutation sweep: break one rule at a time and require the suite to notice.

A mutation that SURVIVES (the suite still passes) is a gap in the suite. Many
of these are what the PHP or Node package does, or what plain Python does,
which is where a port drifts when nobody is looking.

    python tests/sabotage.py

Each file is restored in a `finally`. The suite's output goes to a file and the
verdict is read from the exit code, never through a pipe.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "fancy_git"

# (name, file, find, replace). `find` must occur exactly once.
MUTATIONS = [
    # option injection and transports
    ("a ref beginning with - is not refused", "repository.py", 'if value.startswith("-"):', "if False:"),
    (
        "only -- is refused, not a single dash",
        "repository.py",
        'if value.startswith("-"):',
        'if value.startswith("--"):',
    ),
    (
        "ext:: and fd:: are allowed",
        "repository.py",
        'if re.match(r"(?:ext|fd)::", remote, re.ASCII | re.IGNORECASE):',
        "if False:",
    ),
    (
        "the transport check is case-sensitive",
        "repository.py",
        'if re.match(r"(?:ext|fd)::", remote, re.ASCII | re.IGNORECASE):',
        'if re.match(r"(?:ext|fd)::", remote, re.ASCII):',
    ),
    ("fd:: is allowed", "repository.py", 'r"(?:ext|fd)::"', 'r"(?:ext)::"'),
    ("a remote with a credential is accepted", "repository.py", "if redact(remote) != remote:", "if False:"),
    ("the checkout target is not checked", "repository.py", '_refuse_option(target, "checkout target")', "pass"),
    ("the log ref is not checked", "repository.py", '_refuse_option(ref, "log ref")', "pass"),
    (
        "the push branch is not checked",
        "repository.py",
        '            _refuse_option(branch, "branch")\n        if propose:\n            return OperationProposal("push"',
        '            pass\n        if propose:\n            return OperationProposal("push"',
    ),
    (
        "protocol.ext.allow=never leaves the argument list",
        "repository.py",
        'command = ["git", "-c", "protocol.ext.allow=never", "-C"',
        'command = ["git", "-C"',
    ),
    # config-driven execution
    (
        "diff runs textconv",
        "repository.py",
        '"--binary", "--no-textconv", "--submodule=short"',
        '"--binary", "--submodule=short"',
    ),
    ("diff starts a second git in a submodule", "repository.py", '"--submodule=short", ', ""),
    (
        "diff can fall into --no-index and read outside the repository",
        "repository.py",
        '"--submodule=short", "--date-order"]',
        '"--submodule=short"]',
    ),
    ("hooks run", "process.py", 'settings.append(("core.hooksPath", "/dev/null"))', "pass"),
    (
        "hooks set in config run",
        "process.py",
        'settings += [(f"hook.{event}.enabled", "false") for event in _HOOK_EVENTS]',
        "pass",
    ),
    ("fsmonitor runs", "process.py", '("core.fsmonitor", "false"),', ""),
    ("signature checks run gpg", "process.py", '("log.showSignature", "false"),', ""),
    ("the fd transport is allowed in config", "process.py", '("protocol.fd.allow", "never"),', ""),
    ("git may prompt for a password", "process.py", 'env.setdefault("GIT_TERMINAL_PROMPT", "0")', "pass"),
    (
        "an existing GIT_CONFIG_COUNT is overwritten",
        "process.py",
        "first = int(given) if given.isascii() and given.isdigit() else 0",
        "first = 0",
    ),
    # starting the process
    (
        "a batch file is run through cmd.exe",
        "process.py",
        'if sys.platform == "win32" and is_batch_file(program):',
        "if False:",
    ),
    (
        "a NUL in an argument is passed on",
        "process.py",
        'if any("\\0" in argument for argument in command):',
        "if False:",
    ),
    ("a relative PATH entry is searched", "executable.py", "if not is_absolute(entry, windows=windows):", "if False:"),
    (
        "PATH lookup returns the batch file",
        "executable.py",
        "if kind in _BATCH and batch is None:\n                batch = candidate",
        "if kind in _BATCH:\n                return ExecutableMatch(candidate, batch)",
    ),
    ("the output limit is not enforced", "process.py", "if stdout.exceeded or stderr.exceeded:", "if False:"),
    ("a timeout is reported as success", "process.py", "if timed_out:\n", "if False:\n"),
    ("a signal exit reads as success", "process.py", "exit_code = 128 - exit_code", "exit_code = 0"),
    ("stderr is preferred even when it is '0'", "process.py", "out if falsy(err) else err", "err or out"),
    # redaction
    (
        "only PHP's rules redact",
        "errors.py",
        "return _apply(_SHARED, _apply(_STRICTER, message))",
        "return _apply(_SHARED, message)",
    ),
    (
        "PHP's quadratic assignment prefix",
        "errors.py",
        '(re.compile(r"((?:token|password|passwd|secret)=)[^\\s&#,;\'\\"]+", _FLAGS)',
        '(re.compile(r"\\b([\\w-]*(?:token|password|passwd|secret)=)[^\\s&#,;\'\\"]+", _FLAGS)',
    ),
    (
        "URL userinfo is matched in lower case only",
        "errors.py",
        '(re.compile(r"https?://[^/@\\s]+@(?:[^/?#\\s@\'\\"]*@)*", _FLAGS), _REDACTED),',
        '(re.compile(r"https?://[^/@\\s]+@(?:[^/?#\\s@\'\\"]*@)*", re.ASCII), _REDACTED),',
    ),
    (
        "userinfo stops at the first @",
        "errors.py",
        '(re.compile(r"https?://[^/@\\s]+@(?:[^/?#\\s@\'\\"]*@)*", _FLAGS), _REDACTED),',
        '(re.compile(r"https?://[^/@\\s]+@", _FLAGS), _REDACTED),',
    ),
    ("Atlassian tokens pass", "errors.py", "(?:ATBB|ATATT3|ATCTT3)", "(?:ATBBX)"),
    (
        "the message is not redacted on the way in",
        "errors.py",
        "self.message = redact(message)",
        "self.message = message",
    ),
    (
        "classification checks dirty before conflict",
        "errors.py",
        '    (GitErrorCode.CONFLICT, ("conflict", "unmerged")),\n    (GitErrorCode.DIRTY_WORKTREE, ("local changes", "would be overwritten")),',
        '    (GitErrorCode.DIRTY_WORKTREE, ("local changes", "would be overwritten")),\n    (GitErrorCode.CONFLICT, ("conflict", "unmerged")),',
    ),
    # PHP parity
    ("a branch named 0 is kept, as Node does", "repository.py", "None if falsy(branch) else branch", "branch or None"),
    (
        "an empty log ref is dropped, as Node does",
        "repository.py",
        '        if ref is not None:\n            _refuse_option(ref, "log ref")',
        '        if ref:\n            _refuse_option(ref, "log ref")',
    ),
    # HTTP
    (
        "plain http is sent",
        "http.py",
        'if not request.url.lower().startswith("https://"):',
        'if not request.url.lower().startswith(("https://", "http://")):',
    ),
    (
        "dot segments pass",
        "http.py",
        'if value in (".", ".."):',
        "if False:",
    ),
    ("a base URL may carry credentials", "http.py", 'if "@" in authority:', "if False:"),
    (
        "a base URL may be http",
        "http.py",
        'if not separator or scheme.lower() != "https":',
        "if not separator:",
    ),
    (
        "the default opener follows redirects and opens file: URLs",
        "http.py",
        "self._opener = urllib.request.OpenerDirector()\n",
        "self._opener = urllib.request.build_opener()\n",
    ),
]


def run_suite() -> int:
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as log:
        path = log.name
    with open(path, "w", encoding="utf-8") as out:
        code = subprocess.call(
            [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
            cwd=ROOT,
            stdout=out,
            stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"},
        )
    os.unlink(path)
    return code


def main() -> int:
    if run_suite() != 0:
        print("The unmutated suite fails; fix that before reading any mutation result.")
        return 1
    survived = []
    for name, file, find, replace in MUTATIONS:
        target = SRC / file
        original = target.read_bytes()
        source = original.decode("utf-8")
        if source.count(find) != 1:
            print(f"STALE  {name}: the text to mutate occurs {source.count(find)} times in {file}")
            survived.append(name)
            continue
        try:
            target.write_bytes(source.replace(find, replace).encode("utf-8"))
            code = run_suite()
        finally:
            target.write_bytes(original)
        # 1 is "tests failed". Anything else (a collection error) proves nothing.
        caught = code == 1
        print(f"{'caught' if caught else f'SURVIVED ({code})':8} {name}", flush=True)
        if not caught:
            survived.append(name)
    print(f"\n{len(MUTATIONS) - len(survived)} of {len(MUTATIONS)} mutations caught")
    return 1 if survived else 0


if __name__ == "__main__":
    raise SystemExit(main())
