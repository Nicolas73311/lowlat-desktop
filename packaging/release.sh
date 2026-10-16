#!/bin/sh
# Archive only committed release sources; never the working machine's state.
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n 's/^version = "\([^"]*\)"/\1/p' crates/daemon/Cargo.toml | head -n 1)
tag="v$version"
if [ -n "$(git status --porcelain --untracked-files=normal)" ]; then
    echo 'release: commit all source changes first' >&2
    exit 1
fi
if [ "$(git rev-parse HEAD)" != "$(git rev-parse "$tag^{commit}")" ]; then
    echo "release: HEAD must match $tag" >&2
    exit 1
fi
mkdir -p dist
git archive --format=tar --prefix="lowlat-desktop-$version/" "$tag" | gzip -n > "dist/lowlat-desktop-$version-source.tar.gz"
(cd dist && sha256sum "lowlat-desktop-$version-source.tar.gz" > SHA256SUMS)
echo "release: dist/lowlat-desktop-$version-source.tar.gz"
