#!/usr/bin/env python3
"""ci/oracle-image, held to its contract with a stand-in engine and loopback mirrors; no network.

    ci/oracle-image-test.py

The image comes from the cache when it loads and its identity holds, and is built and saved when not. Each
input is taken from the cache by its digest, else from its mirrors in order; a refused port, a stalled server
and a wrong digest each end in exit 75 naming the input, within the fetch bound; no registry answering is
exit 75 naming the base image; a stalled pull is cut at its bound. A build that fails with every input present
is exit 1 and never called a fetch failure; a built image whose identity differs from the pins is refused and
not saved. The recipe touches no package archive and builds with the network off. The CI image step outlasts
the whole fetch ladder, so a ladder ends in its own exit 75 before the step's timeout. Own code.
"""
import hashlib
import http.server
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DIGEST = 'sha256:' + 'ab' * 32
GOOD = {'a.tar.gz': b'first input\n' * 50, 'b.tar.xz': b'second input\n' * 70}
COMMIT = '0123456789abcdef0123456789abcdef01234567'

FAKE = r'''#!/bin/sh
echo "$(basename "$0") $*" >> "$FAKE_LOG"
case "$1" in
  load) [ "$FAKE_LOAD" = bad ] && { echo 'open: invalid tar header' >&2; exit 1; }; touch "$FAKE_STATE.loaded"; exit 0 ;;
  image) [ -e "$FAKE_STATE.loaded" ] || [ -e "$FAKE_STATE.built" ]; exit $? ;;
  pull) for ok in $FAKE_PULL_OK; do case "$*" in *"$ok"*) exit 0 ;; esac; done
        [ -n "$FAKE_PULL_SLEEP" ] && sleep "$FAKE_PULL_SLEEP"; echo "pull refused" >&2; exit 1 ;;
  build) [ "$FAKE_BUILD" = broken ] && { echo 'ERROR: a recipe step failed' >&2; exit 1; }
         ls "$(eval echo \${$#})/inputs" >> "$FAKE_LOG.ctx"; touch "$FAKE_STATE.built"; exit 0 ;;
  run) if [ "$FAKE_IDENTITY" = bad ] || { [ "$FAKE_IDENTITY" = bad-until-build ] && [ ! -e "$FAKE_STATE.built" ]; }; then
         cat "$FAKE_BAD_ID"; else cat "$FAKE_GOOD_ID"; fi; exit 0 ;;
  save) shift; [ "$1" = -o ] && echo image > "$2"; exit 0 ;;
esac
exit 2
'''


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Mirror:
    """A loopback server: PATH answers its bytes, or stalls when the path holds 'stall'."""

    def __init__(self, files):
        self.files, self.requests = files, []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(h):
                self.requests.append(h.path)
                if 'stall' in h.path:
                    time.sleep(30)
                    return
                body = self.files.get(h.path.strip('/'))
                if body is None:
                    h.send_response(404); h.send_header('Content-Length', '0'); h.end_headers(); return
                h.send_response(200); h.send_header('Content-Length', str(len(body))); h.end_headers()
                h.wfile.write(body)

            def log_message(h, *a):
                pass
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = 'http://127.0.0.1:%d/' % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def refused_url(name):
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return 'http://127.0.0.1:%d/%s' % (port, name)


class OracleImage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        (self.dir / 'bin').mkdir()
        for engine in ('docker', 'podman'):
            fake = self.dir / 'bin' / engine
            fake.write_text(FAKE)
            fake.chmod(0o755)
        self.cache = self.dir / 'cache'
        self.log = self.dir / 'calls'
        self.mirror = Mirror(dict(GOOD, **{'wrong/' + k: b'not the pinned bytes' for k in GOOD},
                                  **{'branch/%s/%s' % (COMMIT, k): v for k, v in GOOD.items()}))
        self.addCleanup(self.mirror.close)
        good = ''.join('sha256 %s %s\n' % (n, 'c%d' % i * 32) for i, n in enumerate(('which', 'getopt'))) + 'libc ldd (test) 1\n'
        (self.dir / 'good-id').write_text(good)
        (self.dir / 'bad-id').write_text(good.replace('c1' * 32, 'ee' * 32))

    def pins(self, urls=None, registries=('one.example/base', 'two.example/base', 'three.example/base'), branch=None):
        urls = urls or {n: [self.mirror.base + n] for n in GOOD}
        lines = ['[image]', 'base_digest = "%s"' % DIGEST,
                 'registries = [%s]' % ', '.join('"%s"' % r for r in registries),
                 'glibc_line = "ldd (test) 1"', '']
        if branch:
            lines += ['[branch]', 'commit = "%s"' % COMMIT, 'url = "%s"' % branch, '']
        for n, body in GOOD.items():
            lines += ['[inputs."%s"]' % n, 'sha256 = "%s"' % sha(body), 'bytes = %d' % len(body),
                      'urls = [%s]' % ', '.join('"%s"' % u for u in urls[n]), '']
        for i, n in enumerate(('which', 'getopt')):
            lines += ['[oracles.%s]' % n, 'sha256 = "%s"' % ('c%d' % i * 32), '']
        path = self.dir / 'pins.toml'
        path.write_text('\n'.join(lines))
        tomllib.loads(path.read_text())
        return path

    def run_image(self, engine='docker', pins=None, pull_ok='one.example', extra=(), **env):
        e = dict(PATH='%s:%s:/usr/bin:/bin' % (self.dir / 'bin', os.path.dirname(shutil.which('timeout'))),
                 FAKE_LOG=str(self.log), FAKE_STATE=str(self.dir / 'state'), FAKE_PULL_OK=pull_ok,
                 FAKE_GOOD_ID=str(self.dir / 'good-id'), FAKE_BAD_ID=str(self.dir / 'bad-id'),
                 FAKE_IDENTITY='good', FAKE_BUILD='ok', FAKE_LOAD='ok', FAKE_PULL_SLEEP='',
                 LITTER_ENGINE=engine, LITTER_PINS=str(pins or self.pins()),
                 LITTER_FETCH_CONNECT='2', LITTER_FETCH_MAX='2', LITTER_PULL_TIMEOUT='3')
        e.update(env)
        t0 = time.time()
        p = subprocess.run([sys.executable, '-I', str(ROOT / 'ci/oracle-image'), '--cache', str(self.cache)] + list(extra),
                           cwd=ROOT, env=e, capture_output=True, text=True, timeout=120)
        self.secs = time.time() - t0
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return p, [l.split()[1] for l in lines], lines

    def assert_fetch_failure(self, p, calls, what):
        self.assertEqual(p.returncode, 75, p.stdout + p.stderr)
        self.assertRegex(p.stdout, r'(?m)^FETCH-FAILURE %s tried: ' % re.escape(what))
        self.assertIn('::error title=Oracle input fetch failure::', p.stdout)
        self.assertIn('not a gate verdict', p.stdout)
        self.assertNotIn('build', calls)
        self.assertFalse((self.cache / 'oracle-image.tar').exists())

    def test_cached_image_with_its_identity_is_used(self):
        self.cache.mkdir()
        (self.cache / 'oracle-image.tar').write_text('image')
        p, calls, _ = self.run_image()
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn('load', calls)
        self.assertNotIn('build', calls)
        self.assertNotIn('pull', calls)
        self.assertEqual(self.mirror.requests, [])

    def test_cached_image_with_another_identity_is_rebuilt(self):
        self.cache.mkdir()
        (self.cache / 'oracle-image.tar').write_text('image')
        p, calls, _ = self.run_image(FAKE_IDENTITY='bad-until-build')
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn('fails its identity', p.stdout)
        self.assertEqual([c for c in calls if c in ('load', 'pull', 'build', 'save')], ['load', 'pull', 'build', 'save'])

    def test_unloadable_cache_falls_back_to_a_build(self):
        self.cache.mkdir()
        (self.cache / 'oracle-image.tar').write_text('torn')
        p, calls, _ = self.run_image(FAKE_LOAD='bad')
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual([c for c in calls if c in ('load', 'build', 'save')], ['load', 'build', 'save'])

    def test_missing_cache_fetches_pulls_builds_offline_and_saves(self):
        p, calls, lines = self.run_image()
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual([c for c in calls if c in ('pull', 'build', 'save')], ['pull', 'build', 'save'])
        build = next(l for l in lines if l.split()[1] == 'build')
        self.assertIn('--network none', build)
        self.assertNotIn('--pull=never', build)
        self.assertIn('--build-arg BASE=one.example/base@' + DIGEST, build)
        self.assertIn('-t localhost/litter-oracle', build)
        self.assertEqual((self.dir / 'calls.ctx').read_text().split(), sorted(list(GOOD) + ['SHA256SUMS']))
        self.assertIn('base %s served by one.example/base' % DIGEST, p.stdout)
        for n, body in GOOD.items():
            self.assertEqual((self.cache / 'inputs' / n).read_bytes(), body)
        self.assertTrue((self.cache / 'oracle-image.tar').is_file())

    def test_podman_builds_with_pull_never(self):
        p, calls, lines = self.run_image(engine='podman')
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertTrue(lines and all(l.startswith('podman ') for l in lines), lines)
        self.assertIn('--pull=never', next(l for l in lines if l.split()[1] == 'build'))

    def test_inputs_come_from_the_cache_by_digest(self):
        (self.cache / 'inputs').mkdir(parents=True)
        for n, body in GOOD.items():
            (self.cache / 'inputs' / n).write_bytes(body)
        pins = self.pins(urls={n: [refused_url(n)] for n in GOOD})
        p, calls, _ = self.run_image(pins=pins)
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual(self.mirror.requests, [])

    def test_an_inputs_directory_of_its_own(self):
        store = self.dir / 'inputs-cache'
        p, calls, _ = self.run_image(extra=['--inputs', str(store)])
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertFalse((self.cache / 'inputs').exists())
        for n, body in GOOD.items():
            self.assertEqual((store / n).read_bytes(), body)

    def test_a_cached_input_with_other_bytes_is_fetched_again(self):
        (self.cache / 'inputs').mkdir(parents=True)
        for n in GOOD:
            (self.cache / 'inputs' / n).write_bytes(b'torn')
        p, calls, _ = self.run_image()
        self.assertEqual(p.returncode, 0, p.stdout)
        for n, body in GOOD.items():
            self.assertEqual((self.cache / 'inputs' / n).read_bytes(), body)

    def test_the_next_mirror_serves_when_the_first_refuses(self):
        pins = self.pins(urls={n: [refused_url(n), self.mirror.base + n] for n in GOOD})
        p, calls, _ = self.run_image(pins=pins)
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn('build', calls)

    def test_the_branch_comes_before_the_mirrors(self):
        branch = self.mirror.base + 'branch/{commit}/{file}'
        p, calls, _ = self.run_image(pins=self.pins(branch=branch))
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual(sorted(self.mirror.requests), sorted('/branch/%s/%s' % (COMMIT, n) for n in GOOD))
        for n in GOOD:
            self.assertIn('%s from %sbranch/%s/%s, sha256 OK' % (n, self.mirror.base, COMMIT, n), p.stdout)

    def test_the_mirrors_serve_when_the_branch_does_not(self):
        branch = refused_url('{commit}/{file}')
        p, calls, _ = self.run_image(pins=self.pins(branch=branch))
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual(sorted(self.mirror.requests), sorted('/' + n for n in GOOD))

    def test_a_fetch_failure_names_the_branch_first(self):
        first = next(iter(GOOD))
        mirrors = [refused_url(first)]
        branch = refused_url('{commit}/{file}')
        p, calls, _ = self.run_image(pins=self.pins(branch=branch, urls={n: mirrors for n in GOOD}))
        self.assert_fetch_failure(p, calls, first)
        self.assertIn('tried: %s %s' % (branch.format(commit=COMMIT, file=first), mirrors[0]), p.stdout)

    def test_a_refused_port_is_a_named_fetch_failure(self):
        urls = {n: [refused_url(n), refused_url(n)] for n in GOOD}
        p, calls, _ = self.run_image(pins=self.pins(urls=urls))
        first = next(iter(GOOD))
        self.assert_fetch_failure(p, calls, first)
        self.assertIn(' '.join(urls[first]), p.stdout)
        self.assertLess(self.secs, 30)

    def test_a_stalled_server_is_a_named_fetch_failure_within_the_bound(self):
        first = next(iter(GOOD))
        p, calls, _ = self.run_image(pins=self.pins(urls={n: [self.mirror.base + 'stall/' + n] for n in GOOD}))
        self.assert_fetch_failure(p, calls, first)
        # two tries of 2 s each, the bound under test, and the start-up
        self.assertLess(self.secs, 20)

    def test_a_wrong_digest_is_a_named_fetch_failure_and_is_not_kept(self):
        first = next(iter(GOOD))
        p, calls, _ = self.run_image(pins=self.pins(urls={n: [self.mirror.base + 'wrong/' + n] for n in GOOD}))
        self.assert_fetch_failure(p, calls, first)
        self.assertIn('pin wants %s' % sha(GOOD[first]), p.stdout)
        self.assertFalse((self.cache / 'inputs' / first).exists())

    def test_no_registry_is_a_named_fetch_failure(self):
        p, calls, _ = self.run_image(pull_ok='nowhere')
        self.assert_fetch_failure(p, calls, 'base image')
        self.assertIn('one.example/base two.example/base three.example/base', p.stdout)

    def test_a_stalled_pull_is_cut_at_its_bound(self):
        p, calls, _ = self.run_image(pull_ok='nowhere', FAKE_PULL_SLEEP='60', LITTER_PULL_TIMEOUT='1')
        self.assert_fetch_failure(p, calls, 'base image')
        self.assertLess(self.secs, 40)

    def test_the_second_registry_serves_when_the_first_refuses(self):
        p, calls, lines = self.run_image(pull_ok='two.example')
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn('--build-arg BASE=two.example/base@' + DIGEST, next(l for l in lines if l.split()[1] == 'build'))

    def test_a_failed_build_is_not_called_a_fetch(self):
        p, calls, _ = self.run_image(FAKE_BUILD='broken')
        self.assertEqual(p.returncode, 1)
        self.assertIn('FAIL oracle-image', p.stdout)
        self.assertNotIn('FETCH-FAILURE', p.stdout)
        self.assertNotIn('save', calls)

    def test_a_built_image_with_another_identity_is_refused(self):
        p, calls, _ = self.run_image(FAKE_IDENTITY='bad')
        self.assertEqual(p.returncode, 1)
        self.assertIn('FAIL oracle-image identity getopt sha256 ' + 'ee' * 32, p.stdout)
        self.assertNotIn('save', calls)
        self.assertFalse((self.cache / 'oracle-image.tar').exists())


def code(text):
    """The lines that run, without comments."""
    return '\n'.join(l for l in text.splitlines() if not l.lstrip().startswith('#'))


def minutes(lines, start, stop):
    for line in lines[start:stop]:
        if line.strip().startswith('timeout-minutes:'):
            return int(line.split(':', 1)[1])
    return None


# Beyond the fetch ladder: loading or saving the image, and the offline build (14 s on a pool block, minutes on
# a hosted runner).
BUILD_ALLOWANCE = 900
# The linux job after the image step: staging, the gate and the uploads.
REST_ALLOWANCE_MINUTES = 30


class Recipe(unittest.TestCase):
    def test_no_package_archive_and_no_network_fetch(self):
        for path in ('ci/oracle.Containerfile', 'ci/build-oracles'):
            text = code((ROOT / path).read_text())
            for word in ('apt-get', 'apt ', 'curl', 'wget', 'git clone', 'pip '):
                self.assertNotIn(word, text, '%s: %s' % (path, word))

    def test_the_inputs_are_checked_twice_in_the_image(self):
        self.assertRegex(code((ROOT / 'ci/build-oracles').read_text()), r'for read in 1 2; do sha256sum -c SHA256SUMS; done')

    def test_the_pins_name_every_input_and_oracle(self):
        p = tomllib.loads((ROOT / 'litter-oracle.toml').read_text())
        self.assertEqual(sorted(p['inputs']), ['debianutils_5.24.tar.xz', 'util-linux-2.42.4.tar.xz', 'which-2.26.tar.gz'])
        self.assertEqual(sorted(p['oracles']), ['dwhich', 'flock', 'getopt', 'which'])
        self.assertEqual(len(p['image']['registries']), 3)
        self.assertRegex(p['branch']['commit'], r'^[0-9a-f]{40}$')
        self.assertEqual(p['branch']['url'], 'https://raw.githubusercontent.com/wolffe-lang/litter/{commit}/{file}')
        for spec in list(p['inputs'].values()) + list(p['oracles'].values()):
            self.assertRegex(spec['sha256'], r'^[0-9a-f]{64}$')
        self.assertIn(p['image']['base_digest'].split(':')[1], (ROOT / 'ci/oracle.Containerfile').read_text())

    def test_step_budget_covers_the_ladder(self):
        src = (ROOT / 'ci/oracle-image').read_text()
        tries = int(re.search(r'^TRIES = (\d+)$', src, re.M).group(1))
        limit = int(re.search(r"LITTER_FETCH_MAX', '(\d+)'", src).group(1))
        pull = int(re.search(r"LITTER_PULL_TIMEOUT', '(\d+)'", src).group(1))
        kill = int(re.search(r"'--kill-after=(\d+)'", src).group(1))
        p = tomllib.loads((ROOT / 'litter-oracle.toml').read_text())
        ladder = sum(len(s['urls']) + ('branch' in p) for s in p['inputs'].values()) * tries * limit
        ladder += len(p['image']['registries']) * (pull + kill)
        lines = (ROOT / '.github/workflows/ci.yml').read_text().splitlines()
        run = next(i for i, l in enumerate(lines) if 'python3 -I ci/oracle-image --cache' in l)
        start = max(i for i in range(run) if lines[i].startswith('      - '))
        step = minutes(lines, start, run + 1)
        self.assertIsNotNone(step, 'the image step has its own timeout-minutes')
        self.assertGreaterEqual(step * 60, ladder + BUILD_ALLOWANCE,
                                'the image step outlasts the ladder (%d s), so the ladder ends by its fetch failure' % ladder)
        job = next(i for i, l in enumerate(lines) if l == '  linux:')
        steps = next(i for i in range(job, len(lines)) if lines[i] == '    steps:')
        self.assertGreaterEqual(minutes(lines, job, steps), step + REST_ALLOWANCE_MINUTES)

    def test_image_and_inputs_are_cached_by_their_recipe(self):
        text = (ROOT / '.github/workflows/ci.yml').read_text()
        linux = text.split('\n  linux:\n', 1)[1].split('\n  macos:\n', 1)[0]
        self.assertNotIn('docker build', linux, 'the image is made by ci/oracle-image, never built bare')
        inputs = re.search(r"key: litter-oracle-inputs-\$\{\{ hashFiles\('litter-oracle.toml'\) \}\}", linux)
        self.assertIsNotNone(inputs, 'the inputs are cached by the pins alone')
        self.assertIn('--inputs "$RUNNER_TEMP/oracle-inputs"', linux)
        restore = linux.index('uses: actions/cache/restore@v4')
        make = linux.index('python3 -I ci/oracle-image --cache')
        save = linux.index('uses: actions/cache/save@v4')
        stage = linux.index('tools/in-container python3 -I tools/oracle.py --identity')
        self.assertLess(restore, make)
        self.assertLess(make, save)
        self.assertLess(save, stage, 'the restored or built image is verified again by the staging step after it')
        key = re.search(r"key: litter-oracle-image-\$\{\{ hashFiles\(([^)]*)\) \}\}", linux)
        self.assertIsNotNone(key, 'the image cache key hashes its recipe')
        for part in ("'ci/oracle.Containerfile'", "'ci/build-oracles'", "'ci/oracle-image'", "'litter-oracle.toml'"):
            self.assertIn(part, key.group(1))
        for what, cache in (('inputs', 'inputs-cache'), ('image', 'image-cache')):
            self.assertIn("      - name: Save the oracle %s for later runs\n        if: ${{ steps.%s.outputs.cache-hit != 'true' }}\n"
                          % (what, cache), linux)


if __name__ == '__main__':
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite([loader.loadTestsFromTestCase(OracleImage), loader.loadTestsFromTestCase(Recipe)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(('PASS' if result.wasSuccessful() else 'FAIL') + ' oracle-image')
    raise SystemExit(not result.wasSuccessful())
