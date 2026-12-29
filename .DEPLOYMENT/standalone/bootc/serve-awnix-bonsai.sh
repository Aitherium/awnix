#!/bin/bash
# Fetch the largest Bonsai that FITS and exec llama-server in the foreground on
# 127.0.0.1:8199, on a box that has the PrismML binary baked in
# (Containerfile.awnix-runner-ai / Containerfile.awnix-ai-full). Runs at FIRST
# BOOT, not build time -- model weights are never baked into online images.
#
# Usage (from awnix-bonsai.service as User=bonsai/runner, or manually as root):
#   /usr/local/sbin/serve-awnix-bonsai.sh [--mesh-provide]
set -euo pipefail

die() { echo "serve-awnix-bonsai: $*" >&2; exit 1; }

MESH_PROVIDE=0
[ "${1:-}" = "--mesh-provide" ] && MESH_PROVIDE=1

CUR_UID="$(id -u)"
CUR_USER="$(id -un 2>/dev/null || echo "$CUR_UID")"

# The unprivileged account that owns downloads and executes llama-server.
# Under awnix-bonsai.service (Type=simple, User=bonsai / User=runner, NoNewPrivileges=yes)
# systemd has already dropped privileges before ExecStart. When invoked manually as root
# (e.g. cloud-init), drop privileges to $BONSAI_USER unless BONSAI_USER=root is set
# explicitly by the build-time load check (awnix-model-load-check.sh).
if [ "$CUR_UID" -eq 0 ]; then
  BONSAI_USER="${BONSAI_USER:-runner}"
else
  BONSAI_USER="${BONSAI_USER:-$CUR_USER}"
  if [ "$BONSAI_USER" != "$CUR_USER" ]; then
    die "must run as $BONSAI_USER (or root to drop privileges) -- got $CUR_USER (uid $CUR_UID)"
  fi
fi

id "$BONSAI_USER" >/dev/null 2>&1 || die "BONSAI_USER=$BONSAI_USER does not exist in this image -- the layer baking this script must create it"

MODEL_DIR=/opt/bonsai/models
# /opt is part of the IMMUTABLE image on an installed bootc system: baked weights can
# be READ there (awnix-ai-offline), but nothing can be written. Downloads and the server
# log go under /var (writable, kept across updates). Boot-smoke 37183526842: the first
# download died "/opt/bonsai/models/...gguf.part: Read-only file system".
VAR_DIR="${BONSAI_VAR_DIR:-/var/lib/bonsai}"
DL_DIR="$VAR_DIR/models"
LOG="$VAR_DIR/server.log"
mkdir -p "$DL_DIR"

if [ "$CUR_UID" -eq 0 ] && [ "$BONSAI_USER" != "root" ]; then
  chown "$BONSAI_USER:$BONSAI_USER" "$VAR_DIR" "$DL_DIR" 2>/dev/null || true
  if command -v sudo >/dev/null 2>&1; then
    exec sudo -u "$BONSAI_USER" -E -- "$0" "$@"
  elif command -v runuser >/dev/null 2>&1; then
    exec runuser -u "$BONSAI_USER" -- env \
      BONSAI_USER="$BONSAI_USER" \
      BONSAI_VAR_DIR="$VAR_DIR" \
      BONSAI_PORT="${BONSAI_PORT:-8199}" \
      AWNIX_MODEL="${AWNIX_MODEL:-}" \
      BONSAI_SIZE="${BONSAI_SIZE:-}" \
      AWNIX_OFFLINE="${AWNIX_OFFLINE:-0}" \
      AWNIX_CTX="${AWNIX_CTX:-65536}" \
      AWNIX_KV="${AWNIX_KV-q4_0}" \
      "$0" "$@"
  else
    die "cannot drop privileges from root to $BONSAI_USER (neither sudo nor runuser available)"
  fi
fi

BIN="$(find /opt/bonsai/bin -name llama-server -type f | head -1)"
[ -n "$BIN" ] && [ -x "$BIN" ] || die "llama-server missing at /opt/bonsai/bin -- image build did not stage it"

# A model is present if it is baked (read-only) or already downloaded.
model_path() {
  if [ -s "$MODEL_DIR/$1" ]; then echo "$MODEL_DIR/$1"; else echo "$DL_DIR/$1"; fi
}
PORT="${BONSAI_PORT:-8199}"
# Every boot runs this (awnix-bonsai.service): a server already answering is left alone,
# never doubled (a second llama-server would only die on bind). Exit 0 so Restart=on-failure
# stays quiet when an existing server already owns the port.
if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
  echo "serving on 127.0.0.1:$PORT (already up)"
  exit 0
fi

# ── pick a model this machine can actually run ──────────────────────────────────────
# The catalogue is awnix-models.yaml and the chooser is awnix-model-select.py.
SELECT=/usr/local/sbin/awnix-model-select.py
[ -x "$SELECT" ] || die "model selector missing at $SELECT -- the image did not ship it"

MODEL_ID="${AWNIX_MODEL:-}"
if [ -z "$MODEL_ID" ] && [ -n "${BONSAI_SIZE:-}" ]; then
  MODEL_ID="bonsai-$(echo "$BONSAI_SIZE" | tr '[:upper:]' '[:lower:]')"
fi

if [ -n "$MODEL_ID" ]; then
  echo "serve-awnix-bonsai: model=$MODEL_ID (explicit)"
  PLAN=$("$SELECT" --model "$MODEL_ID" --plan) || die "no such model: $MODEL_ID"
else
  PLAN=$("$SELECT" --plan) || die "no catalogued model fits this machine.
  Set AWNIX_MODEL=bonsai2-2b to try the smallest anyway, or run inference elsewhere
  and point this box at it."
  MODEL_ID=$(echo "$PLAN" | jq -r .id)
  echo "serve-awnix-bonsai: selected $MODEL_ID for this machine"
fi

MODEL_FILE=$(echo "$PLAN" | jq -r .file)

# AWNIX_OFFLINE=1 (awnix-ai-offline): never download. When the model this machine could
# fit is not baked, serve the largest baked rung of the ladder that is no bigger.
if [ "${AWNIX_OFFLINE:-0}" = "1" ] && [ ! -s "$(model_path "$MODEL_FILE")" ]; then
  for _cand in bonsai2-27b bonsai-27b bonsai2-9b bonsai2-4b bonsai-4b bonsai2-2b bonsai-1.7b; do  # adk AUTO_ORDER; never bonsai-8b
    _p=$("$SELECT" --model "$_cand" --plan 2>/dev/null) || continue
    _f=$(echo "$_p" | jq -r .file)
    [ -s "$(model_path "$_f")" ] || continue
    [ "$(echo "$_p" | jq -r .size_mb)" -le "$(echo "$PLAN" | jq -r .size_mb)" ] || continue
    echo "serve-awnix-bonsai: offline -- $MODEL_ID is not baked; serving baked $_cand"
    PLAN="$_p"; MODEL_ID="$_cand"; MODEL_FILE="$_f"
    break
  done
  [ -s "$(model_path "$MODEL_FILE")" ] || die "offline and no baked model fits (wanted $MODEL_ID)"
fi
NEEDS_JOIN=$(echo "$PLAN" | jq -r .join)
GGUF="$(model_path "$MODEL_FILE")"

if [ ! -s "$GGUF" ]; then
  SIZE_MB=$(echo "$PLAN" | jq -r .size_mb)
  N_URLS=$(echo "$PLAN" | jq -r '.urls | length')
  echo "fetching $MODEL_ID (~${SIZE_MB} MB in ${N_URLS} file(s)) -- the one-time cost"
  echo "this script exists to defer out of the image"

  # Stage under .part and rename only on success so a partial file never occupies $GGUF.
  rm -f "$GGUF.part"
  i=0
  if [ "$NEEDS_JOIN" = "true" ]; then
    echo "$PLAN" | jq -r '.urls[]' | while IFS= read -r url; do
      i=$((i + 1))
      echo "  part $i/$N_URLS"
      curl -fL --progress-bar "$url" >> "$GGUF.part" \
        || die "download failed on $url"
    done
  else
    mapfile -t _sources < <(echo "$PLAN" | jq -r '(.urls + (.fallback_urls // []))[]')
    _got=0
    for url in "${_sources[@]}"; do
      rm -f "$GGUF.part"
      if curl -fL --progress-bar "$url" -o "$GGUF.part"; then
        _got=1; break
      fi
      echo "  source unreachable, trying the next: $url" >&2
    done
    [ "$_got" = "1" ] || die "every source failed for $MODEL_ID"
  fi

  [ -s "$GGUF.part" ] || die "download produced nothing for $MODEL_ID"

  ACTUAL_MB=$(( $(stat -c %s "$GGUF.part") / 1048576 ))
  MIN_MB=$(( SIZE_MB * 95 / 100 ))
  if [ "$ACTUAL_MB" -lt "$MIN_MB" ]; then
    rm -f "$GGUF.part"
    die "got ${ACTUAL_MB}MB, expected ~${SIZE_MB}MB -- a slice is missing. Refusing to
  serve a truncated model; re-run to retry."
  fi

  mv "$GGUF.part" "$GGUF"
  echo "  ok: ${ACTUAL_MB}MB at $GGUF"
fi

# --host 127.0.0.1 ON PURPOSE: never publish an unauthenticated inference server on
# non-loopback interfaces. --reasoning-budget 2048 keeps Bonsai's Qwen3 <think> blocks
# bounded so responses never return empty content.
AWNIX_CTX="${AWNIX_CTX:-65536}"
AWNIX_KV="${AWNIX_KV-q4_0}"
SERVE_ARGS=(
  --model "$GGUF"
  --host 127.0.0.1
  --port "$PORT"
  --ctx-size "$AWNIX_CTX"
  --reasoning-budget 2048
  --alias bonsai-selfhost
)
if [ -n "$AWNIX_KV" ]; then
  SERVE_ARGS+=(-fa on -ctk "$AWNIX_KV" -ctv "$AWNIX_KV")
fi
LEGACY_SERVE_ARGS=(
  --model "$GGUF"
  --host 127.0.0.1
  --port "$PORT"
  --ctx-size 16384
  --reasoning-budget 2048
  --alias bonsai-selfhost
)

# The loader is found by GLOB, not by name (G13): check_awnix_multiarch.py AMA003.
LOADER=""
_loaders=0
for _l in /opt/bonsai/lib/ld-linux-*.so.*; do
  [ -e "$_l" ] || continue
  LOADER="$_l"
  _loaders=$((_loaders + 1))
done
[ "$_loaders" -eq 1 ] || die "expected exactly ONE bundled loader /opt/bonsai/lib/ld-linux-*.so.*, found $_loaders -- 0: the image build did not stage it; >1: the bundle mixes arches"
[ -x "$LOADER" ] || die "bundled loader $LOADER is not executable -- image build did not stage it correctly"

# Symlink ggml backends beside the loader when /opt is writable; on immutable bootc /opt
# is read-only so `cd "$BINDIR"` below ensures ggml scans the binary directory directly.
BINDIR=$(dirname "$BIN")
for _so in "$BINDIR"/libggml*.so*; do
  [ -e "$_so" ] || continue
  ln -sf "$_so" "/opt/bonsai/lib/$(basename "$_so")" 2>/dev/null || true
done

cd "$BINDIR" || die "cannot enter $BINDIR"

# Probe KV-cache flag support before exec so older llama-server forks cleanly fall back
# to the legacy 16k/f16 arguments instead of crash-looping. Avoid piping into `grep -q`
# under `set -o pipefail` (early close triggers SIGPIPE 141 and false downgrades).
if [ -n "$AWNIX_KV" ]; then
  _help_out="$("$LOADER" --library-path /opt/bonsai/lib "$BIN" --help 2>&1 || true)"
  case "$_help_out" in
    *"-ctk"*|*"--cache-type-k"*) ;;
    *)
      echo "WARNING: llama-server does not advertise KV-cache flags ($AWNIX_KV, ctx $AWNIX_CTX) -- falling back to legacy 16k/f16 arguments." >&2
      SERVE_ARGS=("${LEGACY_SERVE_ARGS[@]}")
      ;;
  esac
fi

# Mesh registration is OPT-IN, never automatic. Run inside the same cgroup once the
# foreground server passes /health so systemd supervises the entire lifecycle cleanly.
if [ "$MESH_PROVIDE" = "1" ]; then
  (
    for _ in $(seq 1 120); do
      if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
        echo "registering as community inference capacity (adk mesh provide)"
        adk mesh onboard && adk mesh provide --inference-url "http://127.0.0.1:$PORT/v1" --model bonsai-selfhost \
          || echo "mesh registration did not complete -- Bonsai is running locally regardless"
        exit 0
      fi
      sleep 1
    done
  ) &
fi

echo "serve-awnix-bonsai: starting llama-server in foreground on 127.0.0.1:$PORT (log path: $LOG)"
exec "$LOADER" --library-path /opt/bonsai/lib "$BIN" "${SERVE_ARGS[@]}"
