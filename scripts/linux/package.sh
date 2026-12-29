#!/bin/bash
# No downloads or privileged operations. /deps and /repo are read-only.
set -euo pipefail
test "$(id -u)" != 0
cd /work
export HOME=/work LANG=en_US.UTF-8 PATH=/usr/bin:/bin
mkdir inputs wheels
cp /deps/notices/* inputs/
cp /usr/share/doc/libjpeg-turbo-*/{README,README-turbo.txt} inputs/
cp /usr/share/doc/zlib-devel-*/README inputs/zlib.txt
cp /usr/share/doc/gcc-*/{COPYING3,COPYING.RUNTIME} inputs/
tar xf /deps/runtime.tar.gz
tar xf /deps/ft.tar.xz
tar xf /deps/pillow.tar.gz
cp freetype-*/docs/FTL.TXT inputs/
py=/work/python/bin/python3
"$py" -IB -m pip install --disable-pip-version-check --no-index --no-compile \
    --require-hashes --no-deps --find-links=/deps/wheels -r /deps/linux.lock
(
    cd freetype-*/
    ./configure --prefix=/work/ft --enable-shared --disable-static --without-brotli \
        --without-harfbuzz --without-bzip2 --without-png --with-zlib=yes
    make -j2
    make install
) > ft.log 2>&1 || { tail -50 ft.log; exit 1; }
cp ft/lib/libfreetype.so.6 inputs/
export CC=gcc LDSHARED='gcc -shared' CFLAGS='-O2 -std=gnu11 -fPIC -march=x86-64' CXX=g++ AR=ar MAX_CONCURRENCY=2
"$py" -IB -m pip wheel --no-deps --no-index --no-build-isolation --disable-pip-version-check \
    ./pillow-*/ -w wheels
"$py" -IB -m pip install --no-deps --no-compile --no-index wheels/pillow*.whl
export LD_LIBRARY_PATH=/work/inputs
"$py" -IB -m pip check
"$py" -IB /repo/scripts/linux/build.py /work/inputs /work/out \
    --freetype-sha256 "$(sha256sum inputs/libfreetype.so.6 | cut -d' ' -f1)"
(cd out && sha256sum --strict -c SHA256SUMS.txt)
