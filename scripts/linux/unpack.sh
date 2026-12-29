#!/bin/bash
# Only for a disposable build root with the SHA256-verified EL7 archives.
set -euo pipefail
cd /
for file in /packages/*.rpm; do
    rpm2cpio "$file" | cpio --quiet --no-absolute-filenames -idmu
done
