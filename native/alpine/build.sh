#!/bin/sh
# Build the Linux/arm64 core and host checks. No account or SDK setup.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
rev=f732912783bce13e49a4521af73cbe18356972ff
digest=3a5e24ecd6855456c50e8bcf2cbc4402b32b154353fbe4140fcd03d0f50905a9
[ "$#" -eq 1 ] || { echo 'usage: build.sh NEW_OUTPUT_DIRECTORY' >&2; exit 2; }
out=$1
[ ! -e "$out" ] || { echo "output already exists" >&2; exit 2; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
archive=${AMCORE_SOURCE_ARCHIVE:-"$work/source.tar.gz"}
if [ -z "${AMCORE_SOURCE_ARCHIVE:-}" ]; then
    curl -fLsS --max-time 90 "https://codeload.github.com/InkCitrus/apple-music-native-core/tar.gz/$rev" -o "$archive"
fi
if command -v sha256sum >/dev/null; then
    actual=$(sha256sum "$archive" | awk '{print $1}')
else
    actual=$(shasum -a 256 "$archive" | awk '{print $1}')
fi
[ "$actual" = "$digest" ] || { echo "unexpected source archive" >&2; exit 1; }
mkdir "$work/src" "$work/bin"
tar -xzf "$archive" --strip-components 1 -C "$work/src"
(
    cd "$work/src"
    patch -s -p1 < "$here/alpine.patch"
    cp "$here/overlay/codec/"*.go codec/
    cp "$here/overlay/runtimefiles/"*.go runtimefiles/
    cp "$here/overlay/cmd/amcore/"*.go cmd/amcore/
    export GOOS=linux GOARCH=arm64 CGO_ENABLED=1 GOTOOLCHAIN=local
    export CC="$here/zig-cc" CXX="$here/zig-cxx"
    go mod download
    go mod verify
    flags='-s -w -linkmode external -extldflags=-Wl,-s'
    go build -trimpath -mod=readonly -buildvcs=false -ldflags="$flags" -o "$work/bin/amcore" ./cmd/amcore
    if [ "${AMCORE_TESTS:-0}" = 1 ]; then
        mkdir "$work/bin/tests"
        for package in runtimefiles codec cmd/amcore; do
            go test -c -trimpath -mod=readonly -buildvcs=false -ldflags="$flags" \
               -o "$work/bin/tests/${package##*/}.test" "./$package"
        done
        cp -R codec/testdata "$work/bin/tests/"
    fi
    mkdir "$work/bin/licenses"
    cp LICENSE THIRD_PARTY.md codec/LICENSE.Apple-ALAC audio/LICENSE.miniaudio \
        third_party/LICENSE.mp4ff "$work/bin/licenses/"
    cp "$here/../../LICENSE" "$work/bin/licenses/LICENSE.Twilight"
    cp "$(go env GOROOT)/LICENSE" "$work/bin/licenses/LICENSE.Go"
    cp "$here/README.md" "$work/bin/"
)
mkdir "$out"
cp -R "$work/bin/." "$out/"
