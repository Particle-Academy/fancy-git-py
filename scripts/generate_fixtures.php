<?php

declare(strict_types=1);

/**
 * Writes tests/fixtures/php-reference.json by RUNNING particle-academy/fancy-git.
 *
 *     php scripts/generate_fixtures.php ../fancy-git-php
 *
 * The expected side of every row is the PHP package's own answer. Nothing here is
 * computed by the Python port. Same PHP commit, same file: the random rows come
 * from a fixed seed.
 *
 * `{}` inside a string splits token-shaped fakes so secret scanners leave the file
 * alone, as in the shared redaction-cases.json. Every token here is fake.
 */

use FancyGit\Error\GitException;
use FancyGit\GitRepository;
use FancyGit\Process\ExecutableResolver;
use FancyGit\Process\ProcessResult;
use FancyGit\Process\ProcessRunner;

$source = $argv[1] ?? null;
if ($source === null || ! is_file("$source/vendor/autoload.php")) {
    fwrite(STDERR, "usage: php scripts/generate_fixtures.php <fancy-git-php checkout with vendor/>\n");
    exit(2);
}
require "$source/vendor/autoload.php";
error_reporting(E_ALL & ~E_WARNING);
mt_srand(20261221);

final class Recorder implements ProcessRunner
{
    /** @var list<list<string>> */
    public array $calls = [];

    /** @var list<float|null> */
    public array $timeouts = [];

    /** @param list<string|array{exit:int,stderr:string}> $outputs */
    public function __construct(private array $outputs) {}

    public function run(array $command, ?float $timeout = null): ProcessResult
    {
        $command[4] = '<dir>';
        $this->calls[] = $command;
        $this->timeouts[] = $timeout;
        $next = array_shift($this->outputs) ?? '';
        if (is_array($next)) {
            throw GitException::fromOutput($next['stderr'], $next['exit']);
        }

        return new ProcessResult($next);
    }
}

function split(string $s): string
{
    // Keep scanners quiet: break every token prefix this file uses.
    return (string) preg_replace('/(gh)([pousr]_)|(github_)(pat_)|(gl)([a-z]+-)|(AT)(BB|ATT3)/', '$1$3$5$7{}$2$4$6$8', $s);
}

function pick(array $from): mixed
{
    return $from[mt_rand(0, count($from) - 1)];
}

$out = ['_source' => trim((string) shell_exec('git -C '.escapeshellarg($source).' rev-parse HEAD'))];

// ---------------------------------------------------------------- redaction

$secrets = ['hunter2', 'gh'.'p_FAKEfakeFAKEfakeFAKEfake1234', 'gh'.'o_FAKEfake', 'github_'.'pat_11FAKEFAKE0fakefakeFAKE_fake', 'gl'.'pat-FAKEfakeFAKEfake1234',
    'gl'.'rt-FAKEfakeFAKEfake1234', 'gl'.'soat-FAKEfakeFAKEfake_12', 'glxyz-FAKEfakeFAKEfake1234', 'dXNlcjpwYXNzd29yZA==', 'abc.def-ghi_jkl', 'a', '0', 'word',
    'eyJhbGciOiJIUzI1NiJ9.e30.FAKEsig123', 'token', 'abcdefghijklmnopqrst', "caf\u{e9}secret1234567890"];
$contexts = ['%s', 'Authorization: Bearer %s', 'Authorization: Basic %s', 'authorization:token %s', 'Authorization: %s', 'Proxy-Authorization : Basic %s',
    "AUTHORIZATION:\tBEARER   %s, next", 'xauthorization: %s', 'x-authorization: %s', 'PRIVATE-TOKEN: %s', 'private-token:%s;x', 'Job-Token : %s', 'DEPLOY-TOKEN: %s',
    'my-private-token: %s', 'myprivate-token: %s', 'token=%s', 'private_token=%s&page=2', 'x-secret=%s#frag', 'client_secret=%s, next', 'passwd=%s', 'PASSWORD=%s',
    'password = %s', 'token: %s', 'tokens=%s', 'token==%s', '-token=%s', "\u{e9}token=%s", 'Bearer %s', 'bearer  %s', 'bearer%s', 'xbearer %s', 'https://%s@host/x',
    'http://u:%s@host/x', 'https://u:%s@h1/a and https://%s@h2/b', "'https://oauth2:%s@gitlab.com/g/a.git/'", 'https://host/%s@x', 'x%s', '%sx', '%s %s', '"%s"', "line1\n%s\nline3",
    'fatal: could not read Password for %s', 'a-b-c-token=%s;d-secret=%s', "Authorization:\nBearer\n%s", "Authorization: Bearer %s\r\nX: y"];
$rows = [];
foreach ($contexts as $context) {
    foreach ($secrets as $secret) {
        $input = str_replace('%s', $secret, $context);
        $rows[$input] = GitException::redact($input);
    }
}
$words = ['token', 'password', 'secret=', 'Bearer', 'basic', ':', '=', ' ', '-', '_', '@', '/', 'https://', 'http://', 'authorization', 'proxy-', 'private-token', 'gl', 'pat-', 'ghp_',
    'A1b2C3d4E5f6G7h8I9j0K1', "\n", "\t", ',', ';', '&', '#', "'", '"', '0', 'x', "\u{3a9}", '.', '~', '+', '==', 'github_pat_'];
for ($i = 0; $i < 4000; $i++) {
    $input = '';
    for ($n = mt_rand(2, 9); $n > 0; $n--) {
        $input .= pick($words);
    }
    $rows[$input] = GitException::redact($input);
}
foreach ($rows as $input => $expected) {
    $out['redaction'][] = [split((string) $input), split($expected)];
}

// What PHP lets through. Python must not; the secret is named so both can be checked.
foreach ([
    ['HTTPS://user:hunter2@host/x', 'hunter2'],
    ['ssh://git:hunter2@host/x', 'hunter2'],
    ['ftp://u:hunter2@host/x', 'hunter2'],
    ['https://user:first@hunter2@host/x', 'hunter2'],
    ['https://user:slash/hunter2@host/x', 'hunter2'],
    ['{"access_token":"hunter2","x":1}', 'hunter2'],
    ["{'password': 'hunter2'}", 'hunter2'],
    ['{"client_secret": "hun\"ter2"}', 'ter2'],
    ['{"Authorization":"Bearer hunter2"}', 'hunter2'],
    ['Authorization: Digest username="u", response="hunter2"', 'hunter2'],
    ['Authorization: Bearer "hunter2"', 'hunter2'],
    ['PRIVATE-TOKEN: "hunter2"', 'hunter2'],
    ['password="hunter2"', 'hunter2'],
    ['app password ATBBhunter2hunter2hunter2hunter2 denied', 'hunter2'],
    ['token ATATT3hunter2hunter2hunter2_-hunter2=AB denied', 'hunter2'],
] as [$input, $secret]) {
    $php = GitException::redact($input);
    if (! str_contains($php, $secret)) {
        throw new LogicException("PHP already redacts: $input");
    }
    $out['redactionLeaks'][] = [split($input), $secret, split($php)];
}

// --------------------------------------------------------------- fromOutput

$phrases = ['Authentication failed', 'Permission denied (publickey)', 'CONFLICT (content): Merge conflict in a.txt', 'you have unmerged paths', 'Your local changes to the following files',
    'would be overwritten by checkout', '! [rejected] main -> main (non-fast-forward)', 'Updates were rejected (fetch first)', 'repository not found', 'fatal: ambiguous argument: unknown revision', 'something else', '',
    'AUTHENTICATION', 'Not Found', "fatal: unable to access 'https://u:p@h/x.git/': 403"];
foreach ($phrases as $a) {
    foreach ($phrases as $b) {
        $e = GitException::fromOutput("$a\n$b", $exit = mt_rand(0, 255));
        $out['fromOutput'][] = ["$a\n$b", $exit, $e->errorCode->value, $e->getMessage(), $e->getCode()];
    }
}

// --------------------------------------------------------------- executables

$dirs = [
    true => ['C:\\a', 'C:/b/', '"C:\\c d"', '.', '', '..', 'rel', 'C:x', '\\root', '/root', '\\\\srv\\share', '//srv/share/x', '\\\\srv', '%V%\\x', 'D:\\', '"', '"C:\\q', 'c:\\a\\\\'],
    false => ['/usr/bin', '/', '//', '.', '', '..', 'bin', './bin', '/opt/x/', 'C:\\a', '~/bin', '"/quoted"', '/a b'],
];
$names = ['git', 'git.exe', 'git.CMD', 'git.sh', 'gi.t'];
$exts = [null, '', '.EXE', '.COM;.EXE;.BAT;.CMD', '.CMD;.EXE', ';.exe;;.com', '.PY;.VBS', '.bat'];
for ($i = 0; $i < 1500; $i++) {
    $windows = (bool) mt_rand(0, 1);
    $entries = [];
    for ($n = mt_rand(0, 5); $n > 0; $n--) {
        $entries[] = pick($dirs[$windows]);
    }
    $path = implode($windows ? ';' : ':', $entries);
    $name = pick($names);
    $ext = pick($exts);
    // Files are chosen from the candidates PHP asks about, so hits are common.
    $asked = [];
    ExecutableResolver::find($name, $path, $ext, $windows, function (string $f) use (&$asked): bool {
        $asked[] = $f;

        return false;
    });
    $files = array_values(array_filter($asked, static fn (): bool => mt_rand(0, 3) === 0));
    $found = ExecutableResolver::find($name, $path, $ext, $windows, static fn (string $f): bool => in_array($f, $files, true));
    $out['executables'][] = [$name, $path, $ext, $windows, $files, $asked, $found['path'], $found['batch']];
}
foreach ([true, false] as $windows) {
    foreach (array_unique([...$dirs[true], ...$dirs[false], 'C:', 'C:\\', 'c:/', 'CC:\\x', '1:\\x', '\\\\?\\C:\\x', '///x', '//x', '//x/', '//x/y', "\u{e9}:\\x", ' /x', ' C:\\x']) as $entry) {
        $out['absolute'][] = [$entry, $windows, ExecutableResolver::isAbsolute($entry, $windows)];
    }
}

// --------------------------------------------------------------- repository

function repository(string $method, array $args, array $outputs): array
{
    $runner = new Recorder($outputs);
    $repository = new GitRepository('.', $runner);
    $row = ['method' => $method, 'args' => (object) $args, 'outputs' => $outputs];
    try {
        $result = $repository->{$method}(...$args);
        $row['result'] = $result;
    } catch (GitException $e) {
        $row['error'] = [$e->errorCode->value, $e->getMessage(), $e->getCode()];
    }

    return $row + ['calls' => $runner->calls, 'timeouts' => $runner->timeouts];
}

$fail = static fn (string $stderr, int $exit = 128): array => ['exit' => $exit, 'stderr' => $stderr];
$repo = [];

foreach (["/r\n", "  /r x \r\n", "\0/r\x0B", "/r\u{a0}\n", "/r\f\n"] as $root) {
    foreach (["true\n", "false\n", ' true', 'TRUE'] as $bare) {
        foreach (["main\n", "\n", "0\n", "feature/x\n"] as $branch) {
            $repo[] = repository('info', [], [$root, $bare, $branch, "abc123\n"]);
        }
    }
}
$repo[] = repository('info', ['timeout' => 1.5], ['/r', 'false', '', $fail("fatal: ambiguous argument 'HEAD': unknown revision")]);
$repo[] = repository('info', [], [$fail('fatal: not a git repository')]);
$repo[] = repository('info', [], ['/r', $fail('fatal: Authentication failed for https://u:p@h/')]);

$tails = ['N... 100644 100644 100644 aaa bbb'];
$records = ['# branch.oid abc', '# branch.head main', '# branch.head (detached)', '# branch.head 0', '# branch.upstream origin/main', '# branch.ab +2 -1', '# branch.ab +0 -10', '# branch.ab x',
    '? new file.txt', '? 0', '? ', '! ignored', "u UU N... 100644 100644 100644 100644 a b c both ways.txt", 'junk', '', '0', '1 ', '1 M', '2 R', '# stash 3', '?no-space', '# branch.head '];
foreach (['.', 'M', 'A', 'D', 'R', 'C', 'U', 'T', '?', 'm'] as $x) {
    $records[] = "1 {$x}M {$tails[0]} dir/a b.txt";
    $records[] = "1 .{$x} {$tails[0]} c\u{e9}.txt";
    $records[] = "2 {$x}. {$tails[0]} R100 new name.txt\0old name.txt";
    $records[] = "2 {$x}. {$tails[0]} R100 new.txt\0" . '0';
}
foreach ($records as $record) {
    $repo[] = repository('status', [], ["$record\0"]);
    $repo[] = repository('status', [], [$record]);
}
for ($i = 0; $i < 250; $i++) {
    $some = [];
    for ($n = mt_rand(0, 7); $n > 0; $n--) {
        $some[] = pick($records);
    }
    $repo[] = repository('status', [], [implode("\0", $some)."\0"]);
}

$pieces = ['a', 'abc', '', ' ', "\x1f", "\x1e", "\r", "\t", 'p1 p2', "\u{e9}", 'subject with  spaces ', '0', '-', "\x1e\r"];
$logOutput = static function () use ($pieces): string {
    $text = '';
    for ($n = mt_rand(0, 4); $n > 0; $n--) {
        $fields = [];
        for ($f = pick([7, 7, 7, 7, 7, 7, 8, 6]); $f > 0; $f--) {
            $fields[] = pick($pieces);
        }
        $text .= implode("\0", $fields)."\x1e".pick(["\n", "\n", "\n", "\r\n", '']);
    }

    return $text;
};
foreach ([[], ['ref' => 'main'], ['ref' => 'a..b', 'limit' => 3, 'skip' => 2], ['limit' => 0], ['limit' => -1], ['ref' => ''], ['ref' => '0'], ['ref' => '--output=/tmp/x'], ['ref' => '-'], ['ref' => ' -x'], ['timeout' => 2.0], ['ref' => "\u{e9}t\u{e9}"]] as $args) {
    $repo[] = repository('log', $args, ["a\0b\0\0n\0e\0d\0one\x1e\nc\0d\0a z\0n\0e\0d\0two\x1e\n"]);
}
for ($i = 0; $i < 300; $i++) {
    $repo[] = repository('log', [], [$logOutput()]);
}
$repo[] = repository('log', [], ["\n"]);
$repo[] = repository('log', [], [$fail("fatal: your current branch 'main' does not have any commits yet")]);

$branchPieces = ['main', '*', ' ', '', 'abc', 'origin/main', 'refs/heads/main', 'refs/remotes/origin/main', '0'];
$repo[] = repository('branches', [], ["main\x1f*\x1fabc\x1forigin/main\x1frefs/heads/main\x1e\norigin/main\x1f \x1fabc\x1f\x1frefs/remotes/origin/main\x1e\n"]);
$repo[] = repository('branches', ['timeout' => 9.0], ['']);
$repo[] = repository('branches', [], ["\n"]);
for ($i = 0; $i < 200; $i++) {
    $text = '';
    for ($n = mt_rand(0, 4); $n > 0; $n--) {
        $fields = [];
        for ($f = pick([5, 5, 5, 5, 6, 4]); $f > 0; $f--) {
            $fields[] = pick($branchPieces);
        }
        $text .= implode("\x1f", $fields)."\x1e".pick(["\n", "\n", "\r\n", '']);
    }
    $repo[] = repository('branches', [], [$text]);
}

// Headers as git writes them. A path containing ` b/` is not here: PHP named it
// wrongly at the commit this file records (tests/test_real_git.py covers it).
$patches = ['', "diff --git a/x b/x\n@@ -1 +1 @@\n-a\n+b\n", "diff --git a/old b/new\nsimilarity index 100%\nrename from old\nrename to new\ndiff --git a/s p.txt b/s p.txt\n", "+diff --git a/no b/no\n", " diff --git a/no b/no\n",
    "diff --git a/x/y b/x/y\n", "diff --git \"a/\\303\\251\" \"b/\\303\\251\"\n", "diff --git x x\n", "diff --git a/w b/w\ndiff --git a/y b/y", "-a\rdiff --git a/forged b/forged\n",
    "-a\u{2028}diff --git a/forged b/forged\n", "diff --git a/ b/ b/\n", "diff --cc a.txt\n", "diff --git a/\u{e9} b/\u{e9}\n\ndiff --git a/z b/z\n"];
foreach ($patches as $patch) {
    $repo[] = repository('diff', [], [$patch]);
}
foreach ([['from' => 'HEAD'], ['from' => 'a', 'to' => 'b'], ['to' => 'b'], ['staged' => true], ['staged' => true, 'from' => 'HEAD', 'paths' => ['x', '-y', ' z']], ['paths' => ['--output=x']],
    ['from' => '--output=/tmp/x'], ['to' => '-O/tmp/x'], ['from' => ''], ['paths' => []], ['from' => 'a', 'to' => '--no-index', 'timeout' => 1.0]] as $args) {
    $repo[] = repository('diff', $args, ["diff --git a/x b/x\n"]);
}

$paths = [[], ['a.txt'], ['a', 'b c', '-rf', '--', '', ':/', "\u{e9}"]];
foreach (['stage', 'unstage'] as $method) {
    foreach ($paths as $list) {
        foreach ([false, true] as $propose) {
            $repo[] = repository($method, ['paths' => $list, 'propose' => $propose], []);
        }
    }
    $repo[] = repository($method, ['paths' => ['x'], 'timeout' => 3.5], [$fail("fatal: pathspec 'x' did not match any files")]);
}

$refs = ['main', 'feature/x', '-b', '--orphan', '-', '', '0', ' -x', 'HEAD~1', 'ext::sh', "\u{2014}dash", "\u{2212}x", ':main', '+main', 'a b'];
$remotes = ['origin', 'https://host/x.git', 'git@host:o/n.git', 'ssh://git@host/o/n', '../other', '/abs', 'ext::sh -c id', 'EXT::sh -c id', 'eXt::x', 'fd::7', 'FD::7,8', ' ext::x', 'ext:x', 'text::x', 'http::x', 'x ext::y',
    '--upload-pack=touch pwned', '-u', '--receive-pack=x', '', '0', 'ext::', "\next::x"];
foreach ($refs as $ref) {
    foreach ([false, true] as $propose) {
        $repo[] = repository('checkout', ['target' => $ref, 'propose' => $propose], []);
    }
}
foreach ($remotes as $remote) {
    foreach ([false, true] as $propose) {
        $repo[] = repository('fetch', ['remote' => $remote, 'propose' => $propose], []);
        foreach ([null, 'main', '-f', '--force', ''] as $branch) {
            foreach (['pull', 'push'] as $method) {
                $repo[] = repository($method, ['remote' => $remote, 'branch' => $branch, 'propose' => $propose], []);
            }
        }
    }
}
foreach ($refs as $ref) {
    foreach (['pull', 'push'] as $method) {
        $repo[] = repository($method, ['remote' => 'origin', 'branch' => $ref], []);
    }
}
foreach (['fetch', 'pull', 'push'] as $method) {
    $repo[] = repository($method, [], []);
    $repo[] = repository($method, ['propose' => true], []);
    $repo[] = repository($method, ['timeout' => 30.0], [$fail("fatal: unable to access 'https://user:hunter2@host/x.git/': 403", 1)]);
    $repo[] = repository($method, [], [$fail(' ! [rejected] main -> main (non-fast-forward)', 1)]);
}
$repo[] = repository('pull', ['branch' => 'main'], []);
$out['repository'] = $repo;

// What PHP lets through that Python refuses: a credential inside a remote.
foreach (['https://user:hunter2@host/x', 'https://hunter2@host/x', 'ssh://git:hunter2@host/x', 'https://host/x?private_token=hunter2'] as $remote) {
    foreach (['fetch', 'pull', 'push'] as $method) {
        $row = repository($method, ['remote' => $remote, 'propose' => true], []);
        if (! str_contains((string) json_encode($row['result']), 'hunter2')) {
            throw new LogicException("PHP already refuses: $remote");
        }
        $out['credentialRemotes'][] = $row;
    }
}

$lines = [];
foreach ($out as $section => $value) {
    if (! is_array($value)) {
        $lines[] = json_encode($section).': '.json_encode($value);

        continue;
    }
    $flags = JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR | JSON_PRESERVE_ZERO_FRACTION;
    $lines[] = json_encode($section).": [\n".implode(",\n", array_map(static fn ($row): string => json_encode($row, $flags), $value))."\n]";
    fwrite(STDERR, sprintf("%-20s %d\n", $section, count($value)));
}
file_put_contents(dirname(__DIR__).'/tests/fixtures/php-reference.json', "{\n".implode(",\n", $lines)."\n}\n");
