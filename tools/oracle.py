#!/usr/bin/env python3
"""Byte oracle: litter's programs against the pinned oracles, case by case; no stored answers.

Shape of wolffe-lang/molt 81fa259f tools/oracle.py; own code.

    tools/oracle [--bin-dir target/native] [--only GLOB] [--field DIR]
    tools/oracle --identity
    tools/oracle --self-test

Each case in tests/cases/*.jsonl (one JSON object a line) has a unique `name`, the `tool` it runs (which,
getopt or flock) and its `argv` (after argv[0]; a word that is not UTF-8 is given as {"base64": …}), and may
give `argv0`, `stdin` and `files` ({"text": …} or {"base64": …}, optional "mode"; or {"kind": "dir"} or
{"kind": "symlink", "target": …}), `env` (added to the base environment; a value of null removes a name), `cwd`
(a directory under the case's, where the program starts), `timeout` (seconds, default 10) and `tree: true` to
compare the directory after the run. Both programs run with `argv0`, else the tool's name, as argv[0], in fresh,
identical directories, with PATH=/usr/bin:/bin, LC_ALL=C, TZ=UTC, SHELL=/bin/sh, TERM=dumb and HOME the case's
scratch directory. `$D` in argv[0], an argv word or an env value stands for that directory; in stdout and stderr
the directory's path (as given and resolved) is written back as `$D`, so a program that prints absolute paths
compares across the two directories. stdout, stderr, the status
and, for `tree` cases, every entry's type, mode, target and bytes are compared. A case may give a `script`
instead of `argv`: `/bin/sh -c SCRIPT` runs in the case's directory with `$T` naming the program under test,
reached through a link named for the tool at `.bin/` in that directory (so a message that prints argv[0] masks to
`$D/.bin/TOOL` on both sides; the link is left out of `tree`); the script's own stdout, stderr and status are what
is compared. --self-test checks this machinery with stand-in programs and reads no case.

tests/divergences.json holds published differences: {name: {rule, case_sha256, oracle, litter}}, each outcome
as [stdout hex, stderr text, status, tree]. A case agrees, is reviewed (its outcomes equal the entry exactly),
or differs; a review whose case or outcome moved is stale. Exit 1 on any difference or stale review.

The gate runs in the pinned container (tools/in-container) against /opt/litter-oracle/bin/<tool>, and compares
no case unless every oracle binary there has its sha256 in litter-oracle.toml and the C library is its
glibc_line. --identity prints and checks that alone. --field DIR compares with oracles built elsewhere (the
macOS build of GNU which, say) and never gates.
"""
import argparse, base64, fnmatch, hashlib, json, os, pathlib, shutil, stat, subprocess, sys, tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
ORACLES = pathlib.Path('/opt/litter-oracle')
TOOLS = ('which', 'getopt', 'flock')


def refuse(text):
    print('oracle: REFUSED: ' + text, flush=True)
    sys.exit(2)


def data(spec):
    if 'base64' in spec:
        return base64.b64decode(spec['base64'])
    return spec.get('text', '').encode()


def prepare(work, case):
    work.mkdir(parents=True)
    for name, spec in case.get('files', {}).items():
        dest = work / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        kind = spec.get('kind')
        if kind == 'dir':
            dest.mkdir(exist_ok=True)
        elif kind == 'symlink':
            dest.symlink_to(spec['target'])
            continue
        else:
            dest.write_bytes(data(spec))
        dest.chmod(spec.get('mode', 0o755 if kind == 'dir' else 0o644))


def tree(work):
    out = []
    for path in sorted(work.rglob('*')):
        if path.relative_to(work).parts[0] == '.bin':
            continue
        st = path.lstat()
        entry = [str(path.relative_to(work)), oct(stat.S_IMODE(st.st_mode))]
        if stat.S_ISLNK(st.st_mode):
            entry += ['symlink', os.readlink(path)]
        elif stat.S_ISDIR(st.st_mode):
            entry += ['dir', '']
        else:
            try:
                entry += ['file', path.read_bytes().hex()]
            except OSError as e:
                entry += ['file', 'unreadable: ' + e.strerror]
        out.append(entry)
    return out


def unlock(work):
    for path in [work] + [p for p in work.rglob('*') if p.is_dir() and not p.is_symlink()]:
        path.chmod(0o755)


def masked(out, work):
    """out with the case directory's path, as given and resolved, written back as `$D` (longest first)."""
    for path in sorted({str(work), str(work.resolve())}, key=len, reverse=True):
        out = out.replace(path.encode(), b'$D')
    return out


def command(case, work):
    """The argv a case runs with: its own argv[0], else the tool's name, then its words with `$D` expanded; a
    word given as {"base64": …} is those bytes, as they are."""
    here = lambda v: v.replace('$D', str(work))
    words = [data(a) if isinstance(a, dict) else here(a) for a in case['argv']]
    return [here(case.get('argv0', case['tool']))] + words


def run(binary, case, work):
    prepare(work, case)
    here = lambda v: v.replace('$D', str(work))
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(work), 'LC_ALL': 'C', 'TZ': 'UTC', 'SHELL': '/bin/sh', 'TERM': 'dumb'}
    for k, v in case.get('env', {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = here(v)
    cwd = work / case.get('cwd', '.')
    if 'script' in case:
        (work / '.bin').mkdir()
        link = work / '.bin' / case['tool']
        link.symlink_to(binary)
        env['T'] = str(link)
        argv, exe = ['/bin/sh', '-c', case['script']], '/bin/sh'
    else:
        argv, exe = command(case, work), str(binary)
    try:
        r = subprocess.run(argv, executable=exe, cwd=cwd,
                           env=env, input=data(case.get('stdin', {})), capture_output=True,
                           timeout=case.get('timeout', 10))
        outcome = [masked(r.stdout, work).hex(), masked(r.stderr, work).decode('latin-1'), r.returncode]
    except subprocess.TimeoutExpired:
        outcome = ['', 'HARNESS TIMEOUT', 124]
    outcome.append(tree(work) if case.get('tree') else None)
    unlock(work)
    return outcome


def identity():
    """Every oracle binary at its pinned digest and the C library at its pinned line, or a refusal."""
    pins = tomllib.loads((ROOT / 'litter-oracle.toml').read_text())
    if os.environ.get('LITTER_IN_CONTAINER') != '1':
        refuse('the gate runs in the pinned container (tools/in-container)')
    for name, spec in pins['oracles'].items():
        path = ORACLES / 'bin' / name
        if not path.is_file():
            refuse('no oracle at %s' % path)
        with open(path, 'rb') as f:
            have = hashlib.file_digest(f, 'sha256').hexdigest()
        if have != spec['sha256']:
            refuse('%s is not the pinned binary (sha256 %s, pin wants %s)' % (path, have, spec['sha256']))
        print('oracle: %s %s sha256 %s OK' % (name, spec['what'], have), flush=True)
    libc = subprocess.check_output(['ldd', '--version']).splitlines()[0].decode()
    if libc != pins['image']['glibc_line']:
        refuse('libc identity: %r, pin wants %r' % (libc, pins['image']['glibc_line']))
    print('oracle: %s OK' % libc, flush=True)
    return ORACLES / 'bin'


def clash(names):
    """The first two names that differ only in case, or None."""
    seen = {}
    for n in names:
        if n.lower() in seen and seen[n.lower()] != n:
            return '%s and %s' % (seen[n.lower()], n)
        seen.setdefault(n.lower(), n)
    return None


def check(rows, what, fn):
    """Adds row `what`: fn() true is a pass; an exception is a fail that names it, and the other rows still run."""
    try:
        ok = bool(fn())
    except Exception as e:
        ok, what = False, '%s (%s: %s)' % (what, type(e).__name__, e)
    rows.append((what, ok))


def self_test():
    """The harness's own rows, with two stand-in programs that print where they are and what they got."""
    import tempfile
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        prog = t / 'prog'
        prog.write_text('#!/bin/sh\necho "pwd=$(pwd) path=${PATH-unset} home=$HOME tz=$(/usr/bin/env | /usr/bin/grep -c ^TZ=) arg0=$0"\n'
                        'for a in "$@"; do echo "arg=$a"; done\necho "err in $(pwd)" >&2\nexit 3\n')
        prog.chmod(0o755)
        case = dict(name='self', tool='which', argv=['$D/a/x', 'plain'], cwd='a',
                    env={'PATH': '$D/a:$D/b', 'EXTRA': None}, files={'a/x': {'text': 'x', 'mode': 0o755}})
        one = run(prog, case, t / 'w1' / 'oracle')
        two = run(prog, case, t / 'w2' / 'litter')
        out = bytes.fromhex(one[0]).decode()
        rows.append(('two directories compare equal once masked', one == two))
        rows.append(('$D expands in argv and env; cwd applies', 'arg=$D/a/x' in out and 'path=$D/a:$D/b' in out
                     and 'pwd=$D/a' in out))
        rows.append(('the directory is masked in stderr too', one[1] == 'err in $D/a\n'))
        rows.append(('the status is kept', one[2] == 3))
        rows.append(('HOME is the case directory', 'home=$D' in out))
        unset = run(prog, dict(case, name='self-unset', env={'TZ': None}), t / 'w3' / 'oracle')
        rows.append(('a null env value removes the name', 'tz=1' in out and 'tz=0' in bytes.fromhex(unset[0]).decode()))
        check(rows, 'a case may give its own argv[0]', lambda: command(dict(case, argv0='./mygetopt'), t)[0]
              == './mygetopt' and command(case, t)[0] == 'which')
        check(rows, 'an argv word may be bytes, given as base64', lambda: b'arg=\xe9t\xe9\n' in bytes.fromhex(
            run(prog, dict(case, argv=[{'base64': '6XTp'}]), t / 'w4' / 'oracle')[0]))
        script = dict(name='self-script', tool='flock', script='"$T" one "two words"; echo "s=$?"; ls -a', tree=True)
        check(rows, 'a script case runs the program as $T, by a link the mask makes equal on both sides',
              lambda: run(prog, script, t / 'w5' / 'oracle')[:3] == run(prog, script, t / 'w6' / 'litter')[:3]
              and b'arg0=$D/.bin/flock\narg=one\narg=two words\ns=3\n' in bytes.fromhex(
                  run(prog, script, t / 'w7' / 'oracle')[0]))
        check(rows, "a script case's link is not part of the directory compared",
              lambda: run(prog, script, t / 'w8' / 'oracle')[3] == [])
    rows.append(('names that differ only in case are caught', clash(['which-opt-v', 'which-opt-V']) is not None
                 and clash(['which-opt-v-lower', 'which-opt-v-upper']) is None))
    bad = 0
    for what, ok in rows:
        print('%s oracle-self-test %s' % ('PASS' if ok else 'FAIL', what), flush=True)
        bad += not ok
    print('ORACLE-SELF-TEST rows=%d failed=%d' % (len(rows), bad), flush=True)
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--bin-dir', default='target/native')
    ap.add_argument('--only')
    ap.add_argument('--field', metavar='DIR')
    ap.add_argument('--identity', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.identity:
        identity()
        print('oracle: identity OK', flush=True)
        return 0
    cases = [json.loads(line) for path in sorted((ROOT / 'tests' / 'cases').glob('*.jsonl'))
             for line in path.read_text().splitlines() if line.strip()]
    names = [c['name'] for c in cases]
    if len(names) != len(set(names)):
        refuse('two cases share a name')
    folded = clash(names)
    if folded:
        refuse('cases %s differ only in case, which a case-insensitive disk folds into one directory' % folded)
    for c in cases:
        if c.get('tool') not in TOOLS:
            refuse('case %s names no tool of %s' % (c['name'], ', '.join(TOOLS)))
    selected = [c for c in cases if not a.only or fnmatch.fnmatchcase(c['name'], a.only)]
    out = ROOT / 'target' / 'oracle'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    counts = {'agree': 0, 'reviewed': 0, 'differ': 0, 'stale-review': 0}
    if not selected:
        print('oracle: 0 cases: nothing to compare', flush=True)
        (out / 'summary.json').write_text(json.dumps(dict(counts, cases=0), sort_keys=True) + '\n')
        return 0
    ours = (ROOT / a.bin_dir).resolve()
    for tool in sorted({c['tool'] for c in selected}):
        if not (ours / tool).is_file():
            refuse('no litter %s at %s' % (tool, ours / tool))
    if a.field:
        reference = pathlib.Path(a.field).resolve()
    else:
        reference = identity()
    reviews = json.loads((ROOT / 'tests' / 'divergences.json').read_text())
    print('oracle: %s %s against %s, %d cases' % ('FIELD (non-gating)' if a.field else 'GATE', ours, reference,
                                                  len(selected)), flush=True)
    for case in selected:
        name = case['name']
        work = out / 'work' / name
        oracle = run(reference / case['tool'], case, work / 'oracle')
        litter = run(ours / case['tool'], case, work / 'litter')
        case_sha = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
        review = reviews.get(name)
        if oracle == litter:
            verdict = 'stale-review' if review else 'agree'
        elif review and review.get('case_sha256') == case_sha and review.get('oracle') == oracle and review.get('litter') == litter:
            verdict = 'reviewed'
        else:
            verdict = 'stale-review' if review else 'differ'
        counts[verdict] += 1
        if verdict != 'agree':
            (out / 'diffs').mkdir(exist_ok=True)
            (out / 'diffs' / (name + '.json')).write_text(json.dumps(
                dict(name=name, verdict=verdict, case_sha256=case_sha, oracle=oracle, litter=litter), indent=1) + '\n')
            print('%s %s' % (verdict.upper(), name), flush=True)
    summary = dict(counts, cases=len(selected))
    (out / 'summary.json').write_text(json.dumps(summary, sort_keys=True) + '\n')
    print('oracle: %d cases: %d agree, %d reviewed, %d differ, %d stale reviews' % (
        len(selected), counts['agree'], counts['reviewed'], counts['differ'], counts['stale-review']), flush=True)
    if a.field:
        return 0
    return 1 if counts['differ'] or counts['stale-review'] else 0


if __name__ == '__main__':
    sys.exit(main())
