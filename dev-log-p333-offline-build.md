# P3.33 — offline source build

## Preflight

Starting at `ba166dc8b953`, selected builtin `gmake@=4.4.1~guile`: a small
bootstrap build with an executable that can run a Makefile from stdin.
Read-only checks matched the cached make and compiler-wrapper archives to
their recipe SHA-256 values. The existing clingo module loaded as 5.5.0
without opening a bootstrap database. This worktree has no release worker;
all 31 registry archives matched the worker's lockfile.

Network namespace probes with bubblewrap and unshare failed (permission
denied). No build was attempted. Instead, checked the existing Spack
Landlock sandbox (ABI 8 here) with TCP disabled and an inherited seccomp
filter denying socket creation and io_uring setup. Local stream and
datagram socket creation both failed with permission denied, without a
connection attempt. Next: exercise these restrictions before any solve or
build and require a private, verified source cache.

## Worker prerequisite

`cargo build --release --frozen --offline -j2` succeeded under the same
network restrictions with two CPUs, a disposable HOME and copies of the
cached registry index and checked archives (no extracted source cache).
Removed the registry copy. The release worker is a prerequisite of the
QA driver, not something it will build or download.

## First driver preflight

Mode-selection checks passed: omitting the mode, abbreviating `--build`
or selecting both modes fails. Python 3.9 syntax parsing passed; the
editor syntax check timed out. `--preflight` correctly stopped before
loading Spack inputs because the command launcher passed a socket to the
child. Verified it was not a standard stream. Now close inherited sockets
in the disposable child only and still reject socket-backed stdio. The
parent cleaned up the failed run.

## Paired preflight

`python3 -IB share/spack/qa/pubgrub/check_offline_build.py --preflight`
passed. Clingo 5.5.0 and MaxSAT solved the same GCC request once each
without reuse. MaxSAT had worker traffic and no fallback; both clingo
entry points were forbidden for the native run. Root hashes and the
entire `baseline.graph` matched, including variants, dependency flags
and virtuals. The source preflight verified private copies of every
required archive against the builtin recipes. No install yet.

Ruff reported seven overlong lines. Wrapped them and added an explicit
private-store check for the runtime executable.

## Fail-closed checks

Two `--preflight` runs using a disposable data home rejected a missing
make archive and then a truncated copy, respectively, before installation.
A separate exec child inherited the filter: creating IPv4/IPv6 stream
and datagram sockets was denied, as was opening a checkout file for
writing without truncation. Ruff lint and formatting and Python 3.9
syntax parsing all passed. Ready for the opt-in source run.

## Complete — one real offline build

`python3 -IB share/spack/qa/pubgrub/check_offline_build.py --build`
passed on the first build run (47.2 s including preflight). After the
paired check, the new installer received **only the native MaxSAT
answer** for `gmake@=4.4.1~guile %gcc`. Both install policies were
source-only; fetchers were restricted to the private cache, with no
mirrors, URL retries, upstreams or bootstrap. One package at a time
ran on at most two CPUs. There was no environment, view or module
generation. After reopening the database, the explicit installed DAG
matched. Its own `make --version` reported GNU Make 4.4.1 and a Makefile
read from stdin executed the target with the expected version and name.

The parent removed the disposable tree, including HOME, configuration,
store, stage, reports, temporary files and caches. Sampled real config,
store, state and cache timestamps were unchanged. Removed the locally
built worker and its target directory after validation.

This is one opt-in smoke case, not a general offline installer. It needs
an unprivileged Linux host with Landlock ABI 4+, libseccomp, a release
worker, a configured external GCC, a single cached builtin repository
and one compatible cached clingo 5.5.0 extension. The driver looks up
inputs under the Spack or XDG homes, including the default downloads
cache; it will not provision them. The clingo DAG is a reference only,
not a second source build.
