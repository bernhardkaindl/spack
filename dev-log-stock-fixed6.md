# Stock reference: clingo 6 with the upstream acyclicity fix

2026-12-31, `solver/stock-fixed6-log` from `135eea9d0b58`. This is a local
Release build for comparison, **not** a new TestPyPI wheel or a change to
Spack's shipped solver. No workloads or affected wheels were run here.

The `wip-20` clingo checkout pins clasp at `2f50c8433713`. In an independent
checkout, the **only** source difference was substituting `dev-20` clasp at
the commit below. It defers initial acyclicity propagation until the solver's
post-propagators are active ([potassco/clingo#738](https://github.com/potassco/clingo/issues/738)).
The nested libpotassco pin is `c1b41bb388e5c0eb3b2ea4eea813ed4b2fb2e46d`.

## Rebuild

Start in an empty private directory next to the shared measurement lock.
The original clingo object came from an existing clone; the commands below
fetch the same object directly. Do not recursively reset the clasp gitlink.
Linux x86-64, CPython 3.12.3 with headers, GCC/G++ 14.2.0, Ninja 1.11.1,
GNU ld 2.42. No system install.

```bash
set -eu
umask 077
ulimit -c 0
mkdir scratch
export TMPDIR="$PWD/scratch" PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
unset PYTHONPATH LD_LIBRARY_PATH CFLAGS CXXFLAGS CPPFLAGS LDFLAGS
pin() {
    git init -q "$1"
    git -C "$1" remote add origin "https://github.com/potassco/$2.git"
    git -C "$1" fetch --depth=1 --no-tags origin "$3"
    git -C "$1" checkout -q --detach FETCH_HEAD
    test "$(git -C "$1" rev-parse HEAD)" = "$3"
}
pin src clingo 5f6132db24381fcda55119539709ee7d6782adf6
git -C src submodule update --init --depth=1 --jobs=2 -- \
    third_party/hopscotch-map third_party/imath third_party/ordered-map
pin src/third_party/clasp clasp 6563e046f52319db57576aab4f57e00f85bf9bfd
git -C src submodule init -- third_party/clasp
git -C src/third_party/clasp submodule update --init --depth=1 -- libpotassco
nice -n 15 /usr/bin/python3 -I -B -m pip --disable-pip-version-check \
    --no-cache-dir install --no-compile --only-binary=:all: --target=tools \
    cmake==3.31.6 re2c==4.0
export PATH="$PWD/tools/cmake/data/bin:$PWD/tools/re2c/data/bin:/usr/bin:/bin"
export CC=gcc-14 CXX=g++-14
nice -n 15 flock -w 1800 ../p342-measure.lock timeout -k 30s 2700s bash -eu <<'SH'
ulimit -v 5242880
ulimit -t 900
cmake -S src -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$PWD/prefix" -DCMAKE_INSTALL_LIBDIR=lib \
    -DPYCLINGO_INSTALL_DIR=python -DPython_EXECUTABLE=/usr/bin/python3 \
    -DCLINGO_BUILD_PYTHON=ON -DCLINGO_BUILD_SHARED=ON -DCLINGO_INSTALL=ON \
    -DCLINGO_BUILD_TESTS=OFF -DCLINGO_BUILD_EXAMPLES=OFF -DCLINGO_BUILD_APP=OFF \
    -DCLASP_BUILD_APP=OFF -DCLASP_BUILD_TESTS=OFF -DCLASP_BUILD_EXAMPLES=OFF \
    -DCLASP_USE_LOCAL_LIB_POTASSCO=ON -DLIB_POTASSCO_BUILD_APP=OFF \
    -DLIB_POTASSCO_BUILD_TESTS=OFF -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
    -DCMAKE_SHARED_LINKER_FLAGS="-Wl,-Map,$PWD/build/libclingo.map"
cmake --build build --parallel 2
cmake --install build
SH
```

## Identify the runtime

`6.0.0` alone cannot identify this fix. `build/compile_commands.json`
shows `-O3 -DNDEBUG` on clasp's `src/dependency_graph.cpp` (Git blob
`f78132f535e40b6ed360d23a3ce06a91913a891a`). Its object matched the
`libclasp.a` member byte for byte. The link map and installed library both
place `Clasp::AcyclicityCheck::init` at `0x5bba60`. Clasp is linked into
libclingo, **not** selected by a separate runtime search. The extension
locates that library with `$ORIGIN/../lib`.

| Installed file | ELF build ID for this build |
| --- | --- |
| `prefix/python/clingo.abi3.so` | `1c0a85c6efda2b9c86dd95108bbd6bfbdbeae5b9` |
| `prefix/lib/libclingo.so` | `2644ae6d7f3fdad432606f51d25d2a617fbcb925` |

```bash
git -C src rev-parse HEAD
git -C src/third_party/clasp rev-parse HEAD HEAD:src/dependency_graph.cpp
git -C src/third_party/clasp diff --exit-code HEAD
cmp <(ar p build/lib/libclasp.a dependency_graph.cpp.o) \
    build/third_party/clasp/src/CMakeFiles/libclasp.dir/dependency_graph.cpp.o
grep -Fm1 'libclasp.a(dependency_graph.cpp.o)' build/libclingo.map
grep -Fm1 'Clasp::AcyclicityCheck::init(' build/libclingo.map
nm -C prefix/lib/libclingo.so | grep -F 'Clasp::AcyclicityCheck::init('
readelf -n prefix/python/clingo.abi3.so prefix/lib/libclingo.so | grep 'Build ID'
```

## Correctness checks

Set `SPACK_REFERENCE` to the unchanged stock Spack checkout at
`c43c00b73ec7c206de6431e53f580432577363f9`. Only `prefix/python` is
needed for clingo; the second entry exposes Spack's adapter. Both native
version and package metadata reported 6.0.0. The process mapped the two
files above, and the default V6 control exhausted the search with the
expected optimum `take(1)` at cost 1.

```bash
ulimit -c 0
unset LD_LIBRARY_PATH
export PYTHONPATH="$PWD/prefix/python:$SPACK_REFERENCE/lib/spack"
export PYTHONHASHSEED=0 SPACK_DISABLE_LOCAL_CONFIG=true
nice -n 15 /usr/bin/python3 -B -s -P - <<'PY'
from importlib.metadata import version
from pathlib import Path
import clingo
from clingo.core import version as native_version
from spack.solver import compat

assert Path(clingo.__file__).samefile("prefix/python/clingo.abi3.so")
assert native_version() == (6, 0, 0) and version("clingo") == "6.0.0"
assert compat.clingo() is clingo and compat.clingo_flavor() is compat.ClingoFlavor.V6
print(clingo.__file__, native_version(), version("clingo"), compat.clingo_flavor())
ctl = compat.default_clingo_control()
ctl.add("base", (), "1 { take(1); take(2) } 1. #minimize { X : take(X) }. #show take/1.")
ctl.ground([("base", [])])
models = []
result = ctl.solve(on_model=lambda m: models.append(
    ([str(a) for a in m.symbols(shown=True)], tuple(m.cost))))
assert result.satisfiable and result.exhausted and not result.interrupted
assert models[-1] == (["take(1)"], (1,))
assert str(Path("prefix/lib/libclingo.so").resolve()) in Path("/proc/self/maps").read_text()
PY
```

The reviewed 56-statement inline ASP block from potassco/clingo#738 gave
**UNSAT**, exhausted, zero models and no interruption with **both**
`compat.make_error_control()` and `compat.default_clingo_control()`. Each
used a fresh control, the same base add/ground/solve sequence and normal
optimization. Only the plain ASP block was passed as data, no attachments
or scripts. Its SHA-256 (LF, one trailing newline) was
`9586c959139839f50ff392fcb53a3babed8c01de7fea30cee865970adead0250`.
