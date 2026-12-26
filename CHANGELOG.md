# Changelog

## Unreleased

## 0.1.0 — 2026-12-26

- First experimental release of `which`, `getopt` and `flock`, with one
  archive for Linux x86-64 and one for macOS arm64. Both include the licence,
  training-data permission and third-party notices. The Linux archive uses
  the system glibc; the static PAX build is separate.

- `flock`: util-linux 2.42.4's flock over the shared parser, with 66 hand rows;
  `--fcntl`, `--start` and `--length` are refused. The harness runs a case
  given as a shell script, with the program under test as `$T`.
- `getopt`: util-linux 2.42.4's getopt over the shared parser, with 142 hand
  rows: its own options, the compatible form, `-U`, and quoting for sh, bash,
  csh and tcsh. The harness lets a case give its own argv[0] and words that
  are not UTF-8.
- `which`: GNU which 2.26's search and options over one option parser shared
  by all three programs, with 92 hand rows; its usage, help and version texts
  are litter's own.
- The scaffold: the pinned toolchain (wolf 0.2.45, lupin 0.1.63, wolf-std
  20e8daba) and oracles (GNU which 2.26, util-linux 2.42.4's getopt and flock,
  debianutils 5.24's which), the oracle image built with no package archive and
  the network off, the byte harness, and CI.
- The oracle image takes its three tarballs from the CI cache, then from the
  `oracle-inputs` branch at a pinned commit, then from their mirrors.
- Every build names the clang its release tier uses, and a clang below wolf's
  minimum stops the build by name (`tools/check-clang-floor`).
