#!/bin/bash
# Run on an x86-64 Linux build host. Use a fresh directory outside the checkout.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
base=${1:?choose an empty work path}
python -B "$repo/scripts/linux/fetch.py" "$base"
base=$(realpath "$base")
cp "$repo/scripts/linux/unpack.sh" "$base/image/"
mkdir "$base/work"
docker build --network none --iidfile "$base/id" -f "$repo/scripts/linux/Dockerfile" "$base/image"
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev --user "$(id -u):$(id -g)" \
    -v "$base/deps:/deps:ro" -v "$repo:/repo:ro" -v "$base/work:/work" "$(cat "$base/id")"
mkdir "$base/test"
tar -xzf "$base"/work/out/*.tar.gz -C "$base/test"
xvfb-run -a python -IB "$repo/scripts/linux/verify.py" "$base/test/SimOrb/SimOrb"
