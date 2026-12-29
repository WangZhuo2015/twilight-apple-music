#!/bin/sh
# Use the bundled target C runtime, Zig for ring and SQLite, and Rust's LLD.
set -eu
cd "$(dirname "$0")"
target=aarch64-unknown-linux-musl
host=$(rustc -vV | awk '/^host:/ {print $2}')
base=${MUSL_SYSROOT:-$(rustc --print sysroot)}
test -r "$base/lib/rustlib/$target/lib/self-contained/libc.a" || {
    echo "Install this target with rustup target add $target" >&2
    exit 1
}
command -v zig >/dev/null || { echo "Zig is required" >&2; exit 1; }
export CC_aarch64_unknown_linux_musl="$PWD/zig-cc"
export AR_aarch64_unknown_linux_musl="$PWD/zig-ar"
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER="$(rustc --print sysroot)/lib/rustlib/$host/bin/rust-lld"
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_RUSTFLAGS="--sysroot=$base -C linker-flavor=ld.lld -C target-cpu=cortex-a35 --remap-path-prefix=$HOME/.cargo=/cargo --remap-path-prefix=$PWD=/music/data --remap-path-prefix=$HOME=/home/build"
cargo build --locked --release --target "$target" "$@"
