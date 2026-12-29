#!/bin/sh
# Build the software renderer for a host-provided surface. No device or board SDK required.
set -eu
cd "$(dirname "$0")"
target=aarch64-unknown-linux-musl
host=$(rustc -vV | awk '/^host:/ {print $2}')
base=${MUSL_SYSROOT:-$(rustc --print sysroot)}
libs="$base/lib/rustlib/$target/lib/self-contained"
if [ ! -r "$libs/libc.a" ]; then
    echo "Install this target with rustup target add $target" >&2
    exit 1
fi
# musl provides dlopen in libc. Supply a private link name for -ldl when
# rust-std omits it. Do not modify the toolchain or use host libraries.
work=$(mktemp -d)
trap 'rm -f "$work/libdl.a"; rmdir "$work"' EXIT
ln -s "$libs/libc.a" "$work/libdl.a"
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER="$(rustc --print sysroot)/lib/rustlib/$host/bin/rust-lld"
# Configure only target builds. Host proc macros must still use the host SDK.
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_RUSTFLAGS="--sysroot=$base -C linker-flavor=ld.lld -C target-cpu=cortex-a35 --remap-path-prefix=$HOME=/home/build --remap-path-prefix=$HOME/.cargo=/cargo --remap-path-prefix=$PWD=/music"
cargo rustc --release --locked --no-default-features --target "$target" "$@" -- "-Lnative=$work"
