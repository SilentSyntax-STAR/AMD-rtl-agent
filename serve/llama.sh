#!/usr/bin/env bash
# Local Swift GGUF + verified RDNA Boosts llama.cpp; called only by serve/start.sh.
# For offline fallback, the backend archive must be part of the frozen repository.
set -eo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODEL_ID='Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp'
WEIGHT='Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf'
PORT="${PORT:-8000}"

if [ -n "${MODEL:-}" ]; then
    WEIGHT_PATH="$MODEL"
elif [ -f "/workspace/models/$WEIGHT" ]; then
    WEIGHT_PATH="/workspace/models/$WEIGHT"
else
    WEIGHT_PATH="/models/$WEIGHT"
fi
[ -s "$WEIGHT_PATH" ] || { echo "llama.sh: Swift GGUF not found: $WEIGHT_PATH" >&2; exit 1; }

ARCHIVE="$HERE/vendor/rdna-backend-r156.tar.xz"
DEST="${RDNA_BACKEND_DIR:-/var/tmp/rtlagent-rdna-r156}"
BIN="$DEST/bin/llama-server"
if [ ! -x "$BIN" ]; then
    [ -s "$ARCHIVE" ] || { echo "llama.sh: required RDNA backend archive missing: $ARCHIVE" >&2; exit 1; }
    mkdir -p "$DEST"
    tar -xJf "$ARCHIVE" -C "$DEST"
fi
[ -x "$BIN" ] || { echo 'llama.sh: RDNA backend extraction failed' >&2; exit 1; }

SDK='/opt/python/lib/python3.14/site-packages/_rocm_sdk_devel'
TENSILE_DEFAULT='/opt/python/lib/python3.14/site-packages/_rocm_sdk_libraries/lib/rocblas/library'
export ROCBLAS_TENSILE_LIBPATH="${ROCBLAS_TENSILE_LIBPATH:-$TENSILE_DEFAULT}"
[ -d "$ROCBLAS_TENSILE_LIBPATH" ] || { echo "llama.sh: rocBLAS Tensile directory unavailable: $ROCBLAS_TENSILE_LIBPATH" >&2; exit 1; }
export ROCM_PATH="${ROCM_PATH:-$SDK}"
export HIP_PATH="${HIP_PATH:-$SDK}"
export ROCR_VISIBLE_DEVICES="${ROCR_VISIBLE_DEVICES:-0}"
export LD_LIBRARY_PATH="$DEST/bin:$SDK/lib:${LD_LIBRARY_PATH:-}"

exec "$BIN" \
    -m "$WEIGHT_PATH" --alias "$MODEL_ID" \
    --host 127.0.0.1 --port "$PORT" \
    -ngl 99 --ctx-size 32768 --parallel 1 \
    --batch-size 1024 --ubatch-size 256 \
    --flash-attn on --cache-type-k f16 --cache-type-v f16 \
    --reasoning-format deepseek \
    --reasoning-effort medium \
    --reasoning-budget 4096 \
    --jinja --metrics \
    --spec-type draft-mtp --spec-draft-n-max 2
