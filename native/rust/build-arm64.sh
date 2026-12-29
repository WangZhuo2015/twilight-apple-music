#!/bin/sh
set -eu
cd "$(dirname "$0")"
target=aarch64-unknown-linux-musl
host=$(rustc -vV | awk '/^host:/ {print $2}')
base=${MUSL_SYSROOT:-$(rustc --print sysroot)}
test -r "$base/lib/rustlib/$target/lib/self-contained/libc.a" || {
    echo "Install the target with rustup target add $target" >&2
    exit 1
}
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER="$(rustc --print sysroot)/lib/rustlib/$host/bin/rust-lld"
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_RUSTFLAGS="--sysroot=$base -C linker-flavor=ld.lld --remap-path-prefix=$HOME/.cargo=/cargo --remap-path-prefix=$PWD=/music --remap-path-prefix=$HOME=/home/build"
cargo build --release --locked --target "$target" "$@"
