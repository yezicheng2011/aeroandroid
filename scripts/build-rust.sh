#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export CARGO_TARGET_DIR="$PWD/rust/target"
mkdir -p work
if [[ "${AEROANDROID_UNIVERSAL:-0}" == 1 ]]; then
  for target in aarch64-apple-darwin x86_64-apple-darwin; do
    cargo build --manifest-path rust/Cargo.toml --locked --release --target "$target"
  done
  lipo -create rust/target/{aarch64,x86_64}-apple-darwin/release/libaero_graphics.a -output work/libaero_graphics.a
else
  cargo build --manifest-path rust/Cargo.toml --locked --release
  cp rust/target/release/libaero_graphics.a work/
fi
