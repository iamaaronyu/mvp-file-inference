#!/usr/bin/env bash
# Raw HTTP chunked-upload protocol with curl — for non-Python clients.
# (Python callers should just use FileClient; see upload_with_sdk.py.)
#
# Usage:  ./upload_chunked_curl.sh <file> [gateway_url] [tenant]
set -euo pipefail

FILE="${1:?usage: upload_chunked_curl.sh <file> [gateway] [tenant]}"
GATEWAY="${2:-http://localhost:8080}"
TENANT="${3:-tenant-a}"
PART_SIZE="${PART_SIZE:-8388608}"   # 8 MB — keep under the gateway body limit

FILENAME="$(basename "$FILE")"
SIZE="$(wc -c < "$FILE" | tr -d ' ')"
MIME="$(file --brief --mime-type "$FILE" 2>/dev/null || echo application/octet-stream)"
SHA="$(shasum -a 256 "$FILE" | awk '{print $1}')"

echo "file=$FILENAME size=$SIZE mime=$MIME part_size=$PART_SIZE"

# 1) initiate -> upload_id
UPLOAD_ID="$(curl -fsS -X POST "$GATEWAY/v1/files/uploads" \
  -H "X-Tenant-Id: $TENANT" -H "Content-Type: application/json" \
  -d "{\"filename\":\"$FILENAME\",\"mime_type\":\"$MIME\",\"total_size\":$SIZE,\"sha256\":\"$SHA\"}" \
  | sed -n 's/.*"upload_id":"\([^"]*\)".*/\1/p')"
echo "upload_id=$UPLOAD_ID"

# 2) split into parts and PUT each one
TMPDIR="$(mktemp -d)"
trap 'rm -rf "$TMPDIR"' EXIT
split -b "$PART_SIZE" "$FILE" "$TMPDIR/part-"

N=1
for PART in "$TMPDIR"/part-*; do
  echo "  -> part $N ($(wc -c < "$PART" | tr -d ' ') bytes)"
  curl -fsS -o /dev/null -X PUT "$GATEWAY/v1/files/uploads/$UPLOAD_ID/parts/$N" \
    -H "X-Tenant-Id: $TENANT" \
    -H "Content-Type: application/octet-stream" \
    --data-binary "@$PART"
  N=$((N + 1))
done

# (optional) inspect which parts landed — useful for resume
curl -fsS "$GATEWAY/v1/files/uploads/$UPLOAD_ID" -H "X-Tenant-Id: $TENANT"; echo

# 3) complete -> server reassembles + verifies, returns file_id
echo "complete:"
curl -fsS -X POST "$GATEWAY/v1/files/uploads/$UPLOAD_ID/complete" \
  -H "X-Tenant-Id: $TENANT"; echo
