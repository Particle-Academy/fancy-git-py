"""What a hostile caller, repository or server must not get.

Each scenario that relies on git behaving in some way starts with a control that
shows plain git doing the bad thing, so a pass cannot come from a git that would
not have done it anyway.
"""

from __future__ import annotations

import copy
import logging
import os
import pickle
import re
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

import fancy_git
import fancy_git.executable as executable
from conftest import Sandbox
from fancy_git import GitError, GitErrorCode, GitRepository, SubprocessRunner, resolve_executable
from fancy_git.testing import StubProcessRunner

SECRET = "hunter2-not-a-shape"
SOURCE = Path(__file__).resolve().parent.parent / "src" / "fancy_git"


def everything(error: BaseException) -> str:
    """All the text a logger or a debugger could take from an exception, chain included."""
    parts = []
    seen: BaseException | None = error
    while seen is not None:
        parts += [str(seen), repr(seen), repr(seen.args), repr(vars(seen))]
        parts += traceback.format_exception(type(seen), seen, seen.__traceback__)
        seen = seen.__cause__ or seen.__context__
    return "\n".join(parts)


# ------------------------------------------------------------ option injection


@pytest.mark.parametrize("value", ["--output=pwned", "-x", "-", "--upload-pack=touch pwned", "--", "-c", "--exec=x"])
def test_a_value_that_looks_like_an_option_never_reaches_git(value: str) -> None:
    runner = StubProcessRunner()
    git = GitRepository(".", runner)
    calls: list[Callable[[], object]] = [
        lambda: git.log(value),
        lambda: git.diff(value),
        lambda: git.diff("HEAD", value),
        lambda: git.checkout(value),
        lambda: git.fetch(value),
        lambda: git.pull(value),
        lambda: git.pull("origin", value),
        lambda: git.push(value),
        lambda: git.push("origin", value),
        lambda: git.checkout(value, propose=True),
        lambda: git.fetch(value, propose=True),
        lambda: git.pull("origin", value, propose=True),
        lambda: git.push("origin", value, propose=True),
    ]
    for call in calls:
        with pytest.raises(GitError) as caught:
            call()
        assert caught.value.code is GitErrorCode.INVALID_ARGUMENT
    assert runner.calls == []


def test_paths_come_after_a_double_dash() -> None:
    runner = StubProcessRunner()
    git = GitRepository(".", runner)
    git.stage(["--force"])
    git.unstage(["--worktree"])
    git.diff(paths=["--output=pwned"])
    for call in runner.calls:
        assert call.index("--") < next(
            i for i, arg in enumerate(call) if arg in {"--force", "--worktree"} or "=pwned" in arg
        )


def test_one_string_is_not_a_list_of_paths() -> None:
    runner = StubProcessRunner()
    git = GitRepository(".", runner)
    for call in (git.stage, git.unstage, lambda paths: git.diff(paths=paths)):
        with pytest.raises(TypeError):
            call("abc")
    with pytest.raises(TypeError):
        git.log(limit="1 --all")  # type: ignore[arg-type]
    assert runner.calls == []


def test_an_output_option_writes_no_file(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    sandbox.commit(repo, "first")
    target = sandbox.root / "written.txt"
    sandbox.git(repo, "log", f"--output={target}")
    assert target.exists()  # the control
    target.unlink()
    with pytest.raises(GitError):
        GitRepository(repo).log(f"--output={target}")
    assert not target.exists()


# ------------------------------------------------------------------ transports


@pytest.mark.parametrize("remote", ["ext::sh -c id", "EXT::sh -c id", "Ext::x", "fd::7", "FD::7,8"])
def test_a_transport_that_runs_a_command_is_refused(remote: str) -> None:
    runner = StubProcessRunner()
    git = GitRepository(".", runner)
    for call in (git.fetch, git.pull, git.push):
        for propose in (False, True):
            with pytest.raises(GitError) as caught:
                call(remote, propose=propose)
            assert "transport helper" in str(caught.value)
    assert runner.calls == []


def test_a_configured_ext_remote_does_not_run(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    sandbox.commit(repo, "first")
    marker = sandbox.root / "ran"
    sandbox.git(repo, "config", "remote.evil.url", f"ext::sh -c echo% ran% >% {marker.as_posix()}")
    sandbox.git(repo, "config", "protocol.ext.allow", "always")
    sandbox.git(repo, "fetch", "evil", may_fail=True)
    assert marker.exists()  # the control
    marker.unlink()
    git = GitRepository(repo)
    for call in (git.fetch, lambda remote: git.pull(remote, "main"), lambda remote: git.push(remote, "main")):
        with pytest.raises(GitError) as caught:
            call("evil")
        assert "not allowed" in str(caught.value)
    assert not marker.exists()


def test_fd_is_off_for_every_command(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    sandbox.git(repo, "config", "remote.evil.url", "fd::17")
    with pytest.raises(GitError) as caught:
        GitRepository(repo).fetch("evil")
    assert "'fd' not allowed" in str(caught.value)


# ---------------------------------------------------- hooks and config programs


def plant_hook(sandbox: Sandbox, repo: Path, name: str, marker: Path) -> None:
    hook = repo / ".git" / "hooks" / name
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{sandbox.plant(repo, marker)}\n", newline="\n")
    hook.chmod(0o755)


def test_hooks_do_not_run_unless_asked_for(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    sandbox.commit(repo, "first")
    markers = {name: sandbox.root / name for name in ("post-checkout", "pre-commit", "post-commit", "commit-msg")}
    for name, marker in markers.items():
        plant_hook(sandbox, repo, name, marker)

    def use(git: GitRepository, name: str) -> set[str]:
        (repo / name).write_text("x\n")
        git.stage([name])
        git.commit(name)
        git.checkout("main")
        ran = {hook for hook, marker in markers.items() if marker.exists()}
        for marker in markers.values():
            marker.unlink(missing_ok=True)
        return ran

    assert use(GitRepository(repo, SubprocessRunner(allow_hooks=True)), "a.txt") == set(markers)  # the control
    assert use(GitRepository(repo), "b.txt") == set()
    sandbox.git(repo, "config", "core.hooksPath", (repo / ".git" / "hooks").as_posix())
    assert use(GitRepository(repo), "c.txt") == set()


def test_hooks_set_in_config_do_not_run(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    sandbox.commit(repo, "first")
    marker = sandbox.root / "ran"
    sandbox.git(repo, "config", "hook.mine.event", "post-checkout")
    sandbox.git(repo, "config", "hook.mine.command", sandbox.plant(repo, marker))
    for branch in ("one", "two", "three", "four"):
        sandbox.git(repo, "branch", branch)
    sandbox.git(repo, "checkout", "-q", "one")
    if not marker.exists():
        pytest.skip("this git does not take hooks from config")
    marker.unlink()
    sandbox.git(repo, "-c", "hook.post-checkout.enabled=false", "checkout", "-q", "two")
    if marker.exists():
        pytest.skip("this git has no switch for a hook event")

    GitRepository(repo).checkout("three")
    assert not marker.exists()

    GitRepository(repo, SubprocessRunner(allow_hooks=True)).checkout("four")
    assert marker.exists()


def test_diff_runs_no_program_a_submodule_config_names(sandbox: Sandbox) -> None:
    library = sandbox.repo("library")
    (library / "a.txt").write_text("1\n")
    sandbox.git(library, "add", ".")
    sandbox.commit(library, "first")
    repo = sandbox.repo()
    sandbox.git(repo, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(library), "library")
    sandbox.commit(repo, "first")
    submodule = repo / "library"
    (submodule / "a.txt").write_text("2\n")
    sandbox.git(submodule, "add", ".")
    sandbox.commit(submodule, "second")
    marker = sandbox.root / "ran"
    sandbox.git(submodule, "config", "diff.external", f"{sandbox.plant(submodule, marker)}; true")
    sandbox.git(repo, "config", "diff.submodule", "diff")
    sandbox.git(repo, "diff", "--no-ext-diff", "--no-textconv", may_fail=True)
    assert marker.exists()  # the control
    marker.unlink()

    assert GitRepository(repo).diff().files == ("library",)
    assert not marker.exists()


def test_a_pre_push_hook_does_not_run(sandbox: Sandbox) -> None:
    origin = sandbox.repo("origin")
    sandbox.commit(origin, "first")
    clone = sandbox.clone(origin, "clone")
    marker = sandbox.root / "ran"
    plant_hook(sandbox, clone, "pre-push", marker)
    sandbox.git(clone, "branch", "one")
    GitRepository(clone, SubprocessRunner(allow_hooks=True)).push("origin", "one")
    assert marker.exists()  # the control
    marker.unlink()
    sandbox.git(clone, "branch", "two")
    GitRepository(clone).push("origin", "two")
    assert not marker.exists()


def test_reads_run_no_program_the_repository_names(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    (repo / "a.txt").write_text("1\n")
    (repo / ".gitattributes").write_text("*.txt diff=evil\n")
    sandbox.git(repo, "add", ".")
    sandbox.commit(repo, "first")
    (repo / "a.txt").write_text("2\n")
    marker = sandbox.root / "ran"
    plant = sandbox.plant(repo, marker)
    git = GitRepository(repo)

    for key, control, read in (
        ("core.fsmonitor", ("status",), git.status),
        ("diff.evil.textconv", ("diff",), git.diff),
        ("diff.evil.command", ("diff",), git.diff),
        ("diff.external", ("diff",), git.diff),
        ("core.pager", ("-c", "pager.log=true", "log"), git.log),
    ):
        sandbox.git(repo, "config", key, f"{plant}; false" if key == "core.fsmonitor" else f"{plant}; cat <")
        if key != "core.pager":  # a pager runs only on a terminal, so it has no control here
            sandbox.git(repo, *control, may_fail=True)
            assert marker.exists(), f"the control for {key} did not fire"
            marker.unlink()
        read()
        assert not marker.exists(), key
        sandbox.git(repo, "config", "--unset", key)


def test_a_signature_program_is_not_run_by_log(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    marker = sandbox.root / "ran"
    program = sandbox.root / "gpg.sh"
    program.write_text(f"#!/bin/sh\n{sandbox.plant(repo, marker)}\n", newline="\n")
    program.chmod(0o755)
    tree = sandbox.git(repo, "write-tree").strip()
    raw = sandbox.root / "commit"
    raw.write_text(
        f"tree {tree}\nauthor A <a@example.com> 1 +0000\ncommitter A <a@example.com> 1 +0000\n"
        "gpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\nsigned\n",
        newline="\n",
    )
    commit = sandbox.git(repo, "hash-object", "-t", "commit", "-w", str(raw)).strip()
    sandbox.git(repo, "update-ref", "refs/heads/main", commit)
    sandbox.git(repo, "config", "log.showSignature", "true")
    sandbox.git(repo, "config", "gpg.program", program.as_posix())
    sandbox.git(repo, "log", may_fail=True)
    assert marker.exists()  # the control
    marker.unlink()
    assert GitRepository(repo).log()[0].subject == "signed"
    assert not marker.exists()


def test_settings_join_the_ones_the_host_already_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "Host")
    env = SubprocessRunner().environment()
    pairs = {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))}
    assert pairs == {
        "user.name": "Host",
        "core.fsmonitor": "false",
        "log.showSignature": "false",
        "protocol.ext.allow": "never",
        "protocol.fd.allow": "never",
        "core.hooksPath": "/dev/null",
        "hook.applypatch-msg.enabled": "false",
        "hook.pre-applypatch.enabled": "false",
        "hook.post-applypatch.enabled": "false",
        "hook.pre-commit.enabled": "false",
        "hook.pre-merge-commit.enabled": "false",
        "hook.prepare-commit-msg.enabled": "false",
        "hook.commit-msg.enabled": "false",
        "hook.post-commit.enabled": "false",
        "hook.pre-rebase.enabled": "false",
        "hook.post-checkout.enabled": "false",
        "hook.post-merge.enabled": "false",
        "hook.pre-push.enabled": "false",
        "hook.pre-receive.enabled": "false",
        "hook.update.enabled": "false",
        "hook.proc-receive.enabled": "false",
        "hook.post-receive.enabled": "false",
        "hook.post-update.enabled": "false",
        "hook.reference-transaction.enabled": "false",
        "hook.push-to-checkout.enabled": "false",
        "hook.pre-auto-gc.enabled": "false",
        "hook.post-rewrite.enabled": "false",
        "hook.post-index-change.enabled": "false",
    }
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    allowed = SubprocessRunner(allow_hooks=True).environment()
    assert allowed["GIT_CONFIG_COUNT"] == "5"
    assert "core.hooksPath" not in allowed.values()


# -------------------------------------------------------------- path traversal


@pytest.mark.parametrize("inside", [True, False], ids=["repository", "not a repository"])
def test_diff_cannot_read_files_outside_the_repository(sandbox: Sandbox, inside: bool) -> None:
    where = sandbox.root / "plain"
    if inside:
        where = sandbox.repo()
        sandbox.commit(where, "first")
    else:
        where.mkdir()
    for name in ("one", "two"):
        (sandbox.root / name).write_text(f"SECRET {name}\n", newline="\n")
    absolute = [(sandbox.root / name).as_posix() for name in ("one", "two")]
    assert "SECRET" in sandbox.git(where, "diff", *absolute, may_fail=True)  # the control
    assert "SECRET" in sandbox.git(where, "diff", "--", *absolute, may_fail=True)

    git = GitRepository(where)
    for first, second in (absolute, ("../one", "../two"), ("../one", "../one"), ("/dev/null", absolute[0])):
        for call in (
            lambda a=first, b=second: git.diff(a, b),
            lambda a=first, b=second: git.diff(paths=[a, b]),
            lambda a=first, b=second: git.diff(a, paths=[b]),
            lambda a=first, b=second: git.diff(a, b, paths=["."]),
            lambda a=first, b=second: git.diff(paths=[a, b], staged=True),
        ):
            with pytest.raises(GitError) as caught:
                call()
            assert "SECRET" not in everything(caught.value)


def test_paths_outside_the_repository_cannot_be_staged(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    outside = sandbox.root / "outside.txt"
    outside.write_text("SECRET\n")
    git = GitRepository(repo)
    for path in ("../outside.txt", str(outside), "sub/../../outside.txt"):
        with pytest.raises(GitError) as caught:
            git.stage([path])
        assert "outside repository" in str(caught.value)
    assert git.status().files == ()


# ------------------------------------------------------------ which git, and how


def test_no_shell_is_ever_used() -> None:
    for file in SOURCE.glob("*.py"):
        text = file.read_text(encoding="utf-8")
        assert not re.search(
            r"shell\s*=\s*True|os\.system|os\.popen|getoutput|shlex|shutil\.which\(|eval\(|exec\(", text
        )


def test_arguments_arrive_unchanged(python: Callable[[str], list[str]]) -> None:
    arguments = ["plain", "a b", 'c"d', "100%", "%PATH%", "!x!", "e^f", "g&h", "i|j", "(k)", "l'm", "trailing\\"]
    arguments += ["C:\\a b\\", "", "--flag=1", "$(id)", "`id`", "a\nb", "caf\u00e9", ";", ">x"]
    code = "import sys, json; print(json.dumps(sys.argv[1:]))"
    result = SubprocessRunner().run([*python(code), *arguments])
    import json

    assert json.loads(result.stdout) == arguments


def test_a_command_is_a_list_and_holds_no_nul() -> None:
    runner = SubprocessRunner()
    for command in ("git version", [], ["git", "a\0b"]):
        with pytest.raises(GitError) as caught:
            runner.run(command)
        assert caught.value.code is GitErrorCode.INVALID_ARGUMENT


@pytest.mark.parametrize("name", ["./git", "bin/git", "..\\git", "bin\\git", "C:git"])
def test_a_relative_program_is_refused(name: str) -> None:
    with pytest.raises(GitError) as caught:
        resolve_executable(name)
    assert caught.value.code in (GitErrorCode.INVALID_ARGUMENT, GitErrorCode.NOT_FOUND)


def test_a_planted_git_in_the_working_directory_is_not_run(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = sandbox.repo()
    for name in ("git", "git.exe", "git.com", "git.bat", "git.cmd"):
        (repo / name).write_text("#!/bin/sh\necho planted\n", newline="\n")
        (repo / name).chmod(0o755)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(executable, "_resolved", {})
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", str(Path(sandbox.executable).parent)]))
    assert SubprocessRunner().run(["git", "version"]).stdout.startswith("git version ")

    monkeypatch.setattr(executable, "_resolved", {})
    monkeypatch.setenv("PATH", os.pathsep.join([".", ""]))
    with pytest.raises(GitError) as caught:
        SubprocessRunner().run(["git", "version"])
    assert caught.value.code is GitErrorCode.NOT_FOUND
    assert "current directory is never used" in str(caught.value)
    # A failure is not remembered: with PATH back, the next call works.
    monkeypatch.setenv("PATH", str(Path(sandbox.executable).parent))
    assert resolve_executable("git") == resolve_executable("git")


def test_a_batch_file_is_refused_before_anything_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The rule itself, on every platform: CI runs on Linux, where the test below is skipped.
    started: list[list[str]] = []
    monkeypatch.setattr("fancy_git.process.sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(SubprocessRunner, "_start", lambda _self, command: started.append(command))
    (tmp_path / "git.bat").write_text("")
    with pytest.raises(GitError) as caught:
        SubprocessRunner().run([str(tmp_path / "git.bat"), "version"])
    assert caught.value.code is GitErrorCode.INVALID_ARGUMENT
    assert started == []


@pytest.mark.skipif(sys.platform != "win32", reason="batch files are a Windows matter")
@pytest.mark.parametrize("suffix", [".bat", ".CMD", ".bat.", ".cmd "])
def test_a_batch_file_is_never_started(tmp_path: Path, suffix: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # Run from tmp_path, so a batch file that does start leaves its mark there and
    # nowhere else.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "git.bat").write_text("@echo ran > ran.txt\r\n")
    with pytest.raises(GitError) as caught:
        SubprocessRunner().run([str(tmp_path / f"git{suffix}"), "version"])
    assert caught.value.code is GitErrorCode.INVALID_ARGUMENT
    assert not (tmp_path / "ran.txt").exists()


# --------------------------------------------------------------------- secrets


def test_a_secret_leaves_no_trace_in_the_exception(python: Callable[[str], list[str]]) -> None:
    code = f"import sys; sys.stderr.write('fatal: https://u:{SECRET}@h/ PRIVATE-TOKEN: {SECRET}'); sys.exit(3)"
    program = python("import sys; exec(sys.stdin.read() or 'pass')")
    assert program  # the secret must not be in this test's own arguments, so it comes from the environment
    runner = SubprocessRunner(env={"PLANTED": code})
    with pytest.raises(GitError) as caught:
        runner.run(python("import os; exec(os.environ['PLANTED'])"))
    error = caught.value
    assert error.exit_code == 3
    assert error.__cause__ is None
    assert error.__context__ is None
    assert SECRET not in everything(error)
    assert SECRET not in repr(runner)


def test_a_failed_start_and_a_timeout_chain_nothing(python: Callable[[str], list[str]], tmp_path: Path) -> None:
    runner = SubprocessRunner(timeout=0.5)
    for command in ([str(tmp_path / "nothing-here"), SECRET], [*python("import time; time.sleep(30)"), SECRET]):
        with pytest.raises(GitError) as caught:
            runner.run(command)
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None
        assert SECRET not in f"{caught.value!r}{caught.value.args}{vars(caught.value)}"


def test_redaction_survives_logging_pickling_and_copying(caplog: pytest.LogCaptureFixture) -> None:
    error = GitError(GitErrorCode.AUTH, f"token={SECRET} refused", 7)
    try:
        raise error
    except GitError:
        logging.getLogger("t").exception("failed")
    assert SECRET not in caplog.text
    for twin in (pickle.loads(pickle.dumps(error)), copy.copy(error), copy.deepcopy(error)):
        assert (type(twin), twin.code, str(twin), twin.exit_code) == (GitError, error.code, str(error), 7)


def test_a_remote_with_a_credential_never_reaches_git_or_a_proposal() -> None:
    runner = StubProcessRunner()
    git = GitRepository(".", runner)
    for remote in (
        f"https://user:{SECRET}@host/x",
        f"HTTPS://{SECRET}@host/x",
        f"ssh://git:{SECRET}@host/x",
        f"https://host/x?access_token={SECRET}",
        "https://host/ghp_" + "x" * 30,
    ):
        for call in (git.fetch, git.pull, git.push):
            for propose in (False, True):
                with pytest.raises(GitError) as caught:
                    call(remote, propose=propose)
                assert SECRET not in everything(caught.value).replace(f'"{remote}"', "").split("Traceback")[0]
    assert runner.calls == []
    for remote in ("origin", "https://host:8080/a/b.git", "ssh://git@host:22/a/b", "git@host:a/b.git", "../peer"):
        git.fetch(remote)
    assert len(runner.calls) == 5


@pytest.mark.parametrize(
    "hostile",
    [
        "a-" * 400000,
        "a" * 800000,
        "https://" * 100000,
        "://" * 200000,
        "https://a:" * 80000,
        "bearer " * 100000,
        '"token' * 100000,
        '"token":"' * 80000,
        "authorization:" * 60000,
        " " * 800000,
        "@" * 800000,
        ":" * 800000,
        "https://" + "a@" * 400000,
        "https://x:" + "a/" * 400000,
        "bearer" + " " * 800000,
        "gl" * 400000,
        "private-token" + " " * 800000,
        '"token"' + " " * 800000,
        "'\\" * 400000,
        "token='" * 100000,
    ],
    ids=lambda text: f"{text[:12]!r}",
)
def test_redaction_is_linear_and_still_works_on_hostile_text(hostile: str, tmp_path: Path) -> None:
    """On the first of these Node hangs, and PHP returns the whole message with the secret in it.

    It runs in a child with a hard timeout: a quadratic pattern on this input runs
    for hours, and a test that waits for it never reports.
    """
    source = tmp_path / "in.txt"
    target = tmp_path / "out.txt"
    source.write_text(f"Authorization: Bearer {SECRET}\n{hostile}\npassword={SECRET}", encoding="utf-8")
    child = (
        "import sys, time\n"
        "from fancy_git import redact\n"
        "text = open(sys.argv[1], encoding='utf-8').read()\n"
        "started = time.perf_counter()\n"
        "safe = redact(text)\n"
        "assert time.perf_counter() - started < 3, 'slow'\n"
        "open(sys.argv[2], 'w', encoding='utf-8').write(safe)\n"
    )
    src = str(Path(fancy_git.__file__).resolve().parent.parent)
    try:
        finished = subprocess.run(
            [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {src!r})\n{child}", str(source), str(target)],
            timeout=20,
            capture_output=True,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("redaction did not finish within 20 seconds")
    assert finished.returncode == 0, finished.stderr.decode(errors="replace")[-500:]
    assert SECRET not in target.read_text(encoding="utf-8")


# ---------------------------------------------------------------------- limits


def test_output_over_the_limit_stops_the_command(python: Callable[[str], list[str]]) -> None:
    for stream in ("stdout", "stderr"):
        endless = f"import sys\nwhile True: sys.{stream}.write('x' * 65536)"
        started = time.perf_counter()
        with pytest.raises(GitError) as caught:
            SubprocessRunner(max_output_bytes=200_000).run(python(endless))
        assert caught.value.code is GitErrorCode.CANCELLED
        assert "limit of 200000 bytes" in str(caught.value)
        assert time.perf_counter() - started < 20
    fits = SubprocessRunner(max_output_bytes=10).run(python("import sys; sys.stdout.write('0123456789')"))
    assert fits.stdout == "0123456789"
    big = "import sys; sys.stdout.write('o' * 300000); sys.stderr.write('e' * 300000)"
    both = SubprocessRunner(max_output_bytes=None).run(python(big))
    assert (len(both.stdout), len(both.stderr)) == (300_000, 300_000)


def test_a_timeout_kills_the_whole_tree(python: Callable[[str], list[str]], tmp_path: Path) -> None:
    alive = tmp_path / "alive"
    child = f"import time; time.sleep(3); open({str(alive)!r}, 'w').close()"
    parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
    started = time.perf_counter()
    with pytest.raises(GitError) as caught:
        SubprocessRunner().run(python(parent), 1.5)
    assert caught.value.code is GitErrorCode.CANCELLED
    assert str(caught.value) == "Git operation timed out."
    assert time.perf_counter() - started < 15
    time.sleep(3)
    assert not alive.exists()


def test_the_limits_have_safe_defaults_and_are_checked() -> None:
    runner = SubprocessRunner()
    assert (runner.timeout, runner.max_output_bytes, runner.allow_hooks) == (300.0, 64 * 1024 * 1024, False)
    assert SubprocessRunner(timeout=0).timeout is None
    assert SubprocessRunner(timeout=None).timeout is None
    for bad in ({"timeout": -1}, {"timeout": float("nan")}, {"max_output_bytes": 0}):
        with pytest.raises(GitError):
            SubprocessRunner(**bad)  # type: ignore[arg-type]


def test_a_call_timeout_wins_over_the_default(python: Callable[[str], list[str]]) -> None:
    slow = python("import time; time.sleep(1); print('done')")
    with pytest.raises(GitError):
        SubprocessRunner(timeout=0.2).run(slow)
    assert SubprocessRunner(timeout=0.2).run(slow, 30).stdout.strip() == "done"
    assert SubprocessRunner(timeout=0.2).run(slow, 0).stdout.strip() == "done"


def test_the_child_has_no_input_and_gets_the_extra_environment(python: Callable[[str], list[str]]) -> None:
    code = "import os, sys; print(repr(sys.stdin.read()), os.environ['EXTRA'], os.getcwd())"
    result = SubprocessRunner(env={"EXTRA": "yes"}).run(python(code))
    assert result.stdout.strip() == f"'' yes {os.getcwd()}"


def test_failure_text_comes_from_stderr_then_stdout(python: Callable[[str], list[str]]) -> None:
    code = "import sys; sys.stdout.write({0!r}); sys.stderr.write({1!r}); sys.exit(3)"
    for out, err, expected, kind in (
        ("on stdout", "", "on stdout", GitErrorCode.UNKNOWN),
        ("x", "conflict here", "conflict here", GitErrorCode.CONFLICT),
        ("on stdout", "0", "on stdout", GitErrorCode.UNKNOWN),
    ):
        with pytest.raises(GitError) as caught:
            SubprocessRunner().run(python(code.format(out, err)))
        assert (str(caught.value), caught.value.code, caught.value.exit_code) == (expected, kind, 3)


def test_the_package_imports_nothing_beyond_the_standard_library() -> None:
    code = "import sys, fancy_git, fancy_git.http, fancy_git.testing; print(*{m.split('.')[0] for m in sys.modules})"
    env = {**os.environ, "PYTHONPATH": str(SOURCE.parent)}
    done = subprocess.run([sys.executable, "-S", "-c", code], capture_output=True, text=True, env=env, check=True)
    assert set(done.stdout.split()) - set(sys.stdlib_module_names) <= {"fancy_git", "__main__"}


def test_a_command_killed_by_a_signal_is_a_failure(
    monkeypatch: pytest.MonkeyPatch, python: Callable[[str], list[str]]
) -> None:
    """POSIX reports a signal as a negative return code; it is 128 + the signal, never success."""
    original = SubprocessRunner._start

    def start(self: SubprocessRunner, command: list[str]) -> object:
        process = original(self, command)
        assert process is not None
        real_wait = process.wait

        def wait(timeout: float | None = None) -> int:
            real_wait(timeout)
            process.returncode = -9
            return -9

        process.wait = wait  # type: ignore[method-assign]
        return process

    monkeypatch.setattr(SubprocessRunner, "_start", start)
    with pytest.raises(GitError) as caught:
        SubprocessRunner().run(python("print('partial output')"))
    assert caught.value.exit_code == 137
