# oracle-inputs

This branch holds three files and this README, nothing else. The three files are the release tarballs of the
programs litter is compared against. They are unmodified upstream releases, each under the licence its own
tarball states, kept here only as build inputs for litter's oracle image. No code on this branch is litter's, and
litter's own code is not derived from them.

| File | sha256 | Bytes | Upstream release |
|---|---|---|---|
| `which-2.26.tar.gz` | `758dc7d6fb44b9a2812a2884cacc6d19227dd3258d165357381a752cfa94f4b2` | 205,751 | GNU which 2.26, <https://ftp.gnu.org/gnu/which/>, signed by Carlo Wood (key `8020B2666305EE2FD53E6827C155A4EEE4E527A2`) |
| `util-linux-2.42.4.tar.xz` | `fbd62a100ab7bb8746ba0661255c3c48185b1e9021507c624da01fbc696330ec` | 10,729,748 | util-linux 2.42.4, <https://www.kernel.org/pub/linux/utils/util-linux/v2.42/>, signed by Karel Zak (key `B0C64D14301CC6EFAEDF60E4E4B71D5EEC39C284`) |
| `debianutils_5.24.tar.xz` | `bf79c301ad48e82ddb09d8c0770f6d44294ee9529ae5e54164072f7bf5c57016` | 83,012 | debianutils 5.24, <https://deb.debian.org/debian/pool/main/d/debianutils/>, the digest listed in its `debianutils_5.24.dsc` |

## How litter uses them

litter's oracle image is built with no network. When the build's cache is cold, it fetches each file from this
branch at a pinned commit and accepts it only if its sha256 equals the one in `litter-oracle.toml`. If the branch
cannot be reached, the build tries each program's upstream mirrors next. The image is the only thing that
unpacks these files: it builds the programs with `configure` and `make` and runs them as black boxes.

litter is written from the programs' manuals, POSIX and the behaviour of these builds. Nobody working on litter
reads the source inside these tarballs.
