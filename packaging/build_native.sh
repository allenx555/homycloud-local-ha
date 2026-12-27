#!/bin/sh
# All compiler work is offline. /build/wheels is the sole output mount.
set -eu
arch=$(uname -m)
case "$arch" in
    aarch64|x86_64) ;;
    *) echo 'Unsupported runner architecture' >&2; exit 1 ;;
esac
export SOURCE_DATE_EPOCH=1776038400
export PYTHONHASHSEED=0
export CFLAGS="-O2 -DNDEBUG"
mkdir -p work/cyclonedds raw-wheels wheels
tar -xzf inputs/cyclonedds-source.tar.gz -C work/cyclonedds --strip-components=1
python prepare_python.py
python -m pip install --disable-pip-version-check --no-index --no-deps --no-compile wheelhouse/*.whl
cmake -S work/cyclonedds -B work/c-build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_C_FLAGS_RELEASE="-O2 -DNDEBUG" -DENABLE_LTO=OFF \
  -DCMAKE_INSTALL_PREFIX=/build/work/install -DENABLE_SSL=OFF -DENABLE_SECURITY=OFF \
  -DBUILD_IDLC=OFF -DBUILD_DDSPERF=OFF -DBUILD_EXAMPLES=OFF -DBUILD_TESTING=OFF
cmake --build work/c-build --parallel 3
cmake --install work/c-build
mkdir -p /build/work/install/bin
export CYCLONEDDS_HOME=/build/work/install
export LD_LIBRARY_PATH="$CYCLONEDDS_HOME/lib"
export STANDALONE_WHEELS=1
cd work/python
python setup.py bdist_wheel --dist-dir /build/raw-wheels
python -m auditwheel repair --plat "musllinux_1_2_$arch" --wheel-dir /build/wheels /build/raw-wheels/*.whl
python -m auditwheel show /build/wheels/*.whl
sha256sum /build/wheels/*.whl
