# litter

Small Unix utilities in [wolf](https://github.com/wolffe-lang/wolf-lang): `which`,
`getopt` and `flock`, each compared byte for byte with the tool it stands in for,
for Linux and for PAX.

| Program | Compared with |
|---|---|
| `which` | GNU which 2.26 (and, as a non-gating report, debianutils 5.24's `which`) |
| `getopt` | util-linux 2.42.4's `getopt` |
| `flock` | util-linux 2.42.4's `flock` |

## Status

`which` follows GNU which 2.26: its PATH search, its misses and status, and its
options (`-a`, the dot and tilde options, `--tty-only`, aliases and functions
read from standard input), on 92 hand rows in `tests/cases/`.

`getopt` follows util-linux 2.42.4's: its own options, the compatible form, the
parameters read by the user's optstring and long options (`-a`, `+`, `-` and
`:` modes, POSIXLY_CORRECT, `-U`), and the words printed back quoted for sh,
bash, csh or tcsh, on 142 hand rows.

`flock` follows util-linux 2.42.4's: a lock on a file, a directory or an open
descriptor, shared or exclusive, taken at once, by waiting, or within `-w`
seconds (polled), around a command it starts or execs, on 66 hand rows run as
shell scripts. `--fcntl`, `--start` and `--length` are not offered: open file
description locks are not in wolf's standard library.

The usage, help and version texts are litter's own, published by name in
`tests/divergences.json`. All three programs share one option parser with
getopt_long's rules and glibc's messages (`src/lit/args.lu`).

## How it is checked

The oracles are built from their release tarballs by `configure` and `make` only
(debianutils' `which` is a shell script, installed by its name), in one image
that touches no package archive: `buildpack-deps:noble` (Ubuntu 24.04 with gcc,
make and python3) pinned by its index digest, plus the three tarballs pinned by
digest, built with the network off (`ci/oracle.Containerfile`,
`ci/build-oracles`). `ci/oracle-image` finds each tarball in the CI cache, else
on this repository's `oracle-inputs` branch at a pinned commit (the three
tarballs, unmodified, kept only as build inputs), else at its mirrors; it pulls
the base from the first of three registries that serve it, and bounds every
fetch. An input nobody serves is reported as a fetch failure, never as a test
result. The built image must hold each oracle at the sha256 in
`litter-oracle.toml`.

In CI, litter is built on the runner: wolf's release tier compiles through
clang, which the oracle image does not hold. Only the oracles' identity check
and the comparison run inside the image. That clang is the runner's own and is
not pinned: every run prints its version (`tools/check-clang-floor`, and each
release build's `build: release clang:` line), and one below wolf's minimum
(clang 15 for wolf 0.2.45) stops the build with wolf's own refusal rather than
leaving a native-only build.

`tools/oracle` runs every case in `tests/cases/` through the oracle and through
litter, under the tool's own name, with `LC_ALL=C`, and compares standard
output, standard error, the exit status and, where a case asks, the files left
behind. A difference is either fixed or published by name in
`tests/divergences.json` with its exact bytes. The C locale comes first.

## Clean room

litter is written from POSIX, the tools' manuals and `--help`, and black-box
runs of the pinned builds. No source of GNU which, util-linux, debianutils,
glibc, busybox, toybox or any BSD's versions of these tools is read.

## Building and testing

    tools/fetch-toolchain     # the pinned wolf, lupin and std, by digest
    tools/build               # target/{native,release}/{which,getopt,flock}
    tools/check-test          # unit tests: checked machine, native, lupin
    tools/check-fmt
    tools/oracle              # the byte comparison, in the oracle image
    tools/gate                # all of the above

litter builds on the host: its release tier needs clang, which the oracle
image does not hold. `tools/in-container` runs a command in the oracle image as
the calling user (podman by default; `LITTER_ENGINE=docker` for docker), and
makes the image first when the engine lacks it.

## On PAX

litter is meant to ship on PAX as `/bin/which`, `/bin/getopt` and `/bin/flock`.

## Licence

GPL-3.0-or-later with the wolf Training Data Permission: see `LICENSE` and
`LICENSE-TRAINING-DATA`. The oracles' tarballs are other projects' releases
under their own licences, used only as build inputs.
