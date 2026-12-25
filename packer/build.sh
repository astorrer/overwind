#!/bin/sh
# Rebuild docs/packer.wasm from the official liblzma source. Needs curl and uv.
set -eu
cd "$(dirname "$0")"
version=5.8.4
sum=0014c7886930454fe8bd4228665b51af55eeae560ea135c9c4cd33f55b2591d9
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL -o "$work/xz.tar.gz" \
    "https://github.com/tukaani-project/xz/releases/download/v$version/xz-$version.tar.gz"
echo "$sum  $work/xz.tar.gz" | sha256sum -c - >&2
tar xzf "$work/xz.tar.gz" -C "$work"
s=$work/xz-$version/src
l=$s/liblzma
uv run -q --no-project --with ziglang==0.17.1 python -m ziglang cc \
    -target wasm32-wasi -mexec-model=reactor -O3 -s -std=c11 \
    -DHAVE_STDBOOL_H -DHAVE_STDINT_H -DHAVE_INTTYPES_H -DHAVE_STRING_H -DHAVE_LIMITS_H \
    -DHAVE_ENCODERS -DHAVE_DECODERS -DHAVE_ENCODER_LZMA1 -DHAVE_DECODER_LZMA1 \
    -DHAVE_MF_BT4 -DHAVE_MF_HC4 -DHAVE_MF_HC3 -DHAVE_MF_BT2 -DHAVE_MF_BT3 \
    -DHAVE_CHECK_CRC32 -DSIZEOF_SIZE_T=4 -DLZMA_API_STATIC -DTUKLIB_SYMBOL_PREFIX=lzma_ \
    -DASSUME_RAM=128 -DNDEBUG \
    -I"$l/api" -I"$l/common" -I"$l/check" -I"$l/lz" -I"$l/lzma" -I"$l/rangecoder" \
    -I"$l/delta" -I"$l/simple" -I"$s/common" \
    packer.c \
    "$l"/common/common.c "$l"/common/alone_decoder.c \
    "$l"/common/filter_common.c "$l"/common/filter_encoder.c "$l"/common/filter_buffer_encoder.c \
    "$l"/check/crc32_fast.c "$l"/lz/lz_encoder.c "$l"/lz/lz_encoder_mf.c "$l"/lz/lz_decoder.c \
    "$l"/lzma/fastpos_table.c "$l"/lzma/lzma_decoder.c "$l"/lzma/lzma_encoder.c \
    "$l"/lzma/lzma_encoder_optimum_fast.c "$l"/lzma/lzma_encoder_optimum_normal.c \
    "$l"/lzma/lzma_encoder_presets.c "$l"/rangecoder/price_table.c \
    -o ../docs/packer.wasm
sha256sum ../docs/packer.wasm
