#!/usr/bin/env bash
# End-to-end check of a protected Vercel preview against its real storage bucket.
#
#   tools/preview_e2e.sh https://<preview>.vercel.app
#
# Uses `vercel curl` (signed in to the lilos-growth team) to pass deployment protection, and plain curl for the
# signed storage URLs. Checks: a site photo uploads straight to the bucket, is cleaned (no EXIF/GPS left), prints in
# the preview, survives into an order's own copy, and, when the preview auto-approves orders, downloads as its own
# sheet from the stored packet. Exits non-zero on the first failed check.
# E2E_DIRECT=1 talks to the URL with plain curl instead (a local run: uvicorn and a local S3).
set -euo pipefail

URL="${1:?usage: tools/preview_e2e.sh https://<preview>.vercel.app}"
URL="${URL%/}"
SCOPE="lilos-growth"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PHOTO="$HERE/tests/fixtures/site-photo-with-gps.jpg"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

fetch() {  # fetch URL CURL-ARGS...: through `vercel curl` for a protected preview, plain curl when E2E_DIRECT is set
  local target="$1"; shift
  if [ -n "${E2E_DIRECT:-}" ]; then curl "$@" "$target"; else npx --yes vercel@latest curl "$target" --scope "$SCOPE" -- "$@" 2>/dev/null; fi
}
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; exit 1; }
api() {  # api METHOD PATH [JSON]: the response body; the HTTP status goes to $WORK/status
  local method="$1" path="$2" body="${3:-}"
  local args=(-s -X "$method" -o "$WORK/body" -w '%{http_code}')
  [ -n "$body" ] && args+=(-H 'Content-Type: application/json' --data "$body")
  fetch "$URL$path" "${args[@]}" > "$WORK/status"
  cat "$WORK/body"
}
status() { cat "$WORK/status"; }
field() { sed -n "s/.*\"$1\":\"\([^\"]*\)\".*/\1/p"; }
pages() { LC_ALL=C grep -o '"/9j/' | wc -l | tr -d ' '; }  # base64 JPEG page images

JOB='"customer":"Sample Homeowner","address":"123 Sample St","contractor":"Sample Electric, LLC","license_number":"ROC 000000","jurisdiction_key":"oro-valley-az","location":"attached_garage","charger_amps":40,"run_ft":30,"trench_ft":0,"service_amps":200,"open_breaker_spaces":4,"home":{"square_feet":2000,"range_va":12000,"cooling_va":7200}'

# 1. Upload: a signed slot, the file straight to the bucket, then the server finishes it.
SIZE=$(wc -c < "$PHOTO" | tr -d ' ')
SLOT=$(api POST /api/photos "{\"content_type\":\"image/jpeg\",\"size_bytes\":$SIZE}")
[ "$(status)" = "200" ] || fail "upload slot ($(status)): $SLOT"
ID=$(echo "$SLOT" | field id)
UPLOAD=$(echo "$SLOT" | field upload_url)
pass "upload slot $ID"
PUT=$(curl -s -o /dev/null -w '%{http_code}' -X PUT -H 'Content-Type: image/jpeg' --data-binary "@$PHOTO" "$UPLOAD")
[ "$PUT" = "200" ] || fail "PUT to the bucket answered $PUT"
pass "photo sent straight to the bucket"
DONE=$(api POST "/api/photos/$ID/finish" '{}')
[ "$(status)" = "200" ] || fail "finish ($(status)): $DONE"
pass "finished: $(echo "$DONE" | sed -n 's/.*"width":\([0-9]*\),"height":\([0-9]*\).*/\1 x \2 (rotated upright from 1600 x 1200)/p')"
curl -s -o "$WORK/clean.jpg" "$(echo "$DONE" | field thumbnail_url)"
[ "$(head -c 2 "$WORK/clean.jpg" | od -An -tx1 | tr -d ' \n')" = "ffd8" ] || fail "the cleaned photo isn't a JPEG"
LC_ALL=C grep -aq 'Exif' "$WORK/clean.jpg" && fail "the cleaned photo still carries EXIF"
LC_ALL=C grep -aq 'Exif' "$PHOTO" || fail "the test photo should carry EXIF"
pass "cleaned copy has no EXIF (the original had GPS, camera and time tags)"

# 2. The preview prints it on a Site Photos sheet.
PHOTOS="[{\"id\":\"$ID\",\"slot\":\"panel_open\",\"caption\":\"Garage, north wall\"}]"
PLAIN=$(api POST /api/public/preview/ev-charger "{$JOB}" | pages)
[ "$(status)" = "200" ] || fail "preview without photos ($(status))"
WITH_BODY=$(api POST /api/public/preview/ev-charger "{$JOB,\"photos\":$PHOTOS}")
[ "$(status)" = "200" ] || fail "preview with photos ($(status)): $(echo "$WITH_BODY" | head -c 300)"
WITH=$(echo "$WITH_BODY" | pages)
echo "$WITH_BODY" | LC_ALL=C grep -q '"file_stem":"site-photos"' || fail "the preview's documents have no site-photos sheet"
[ "$WITH" -eq $((PLAIN + 1)) ] || fail "preview pages: $PLAIN without photos, $WITH with one photo"
pass "preview: $PLAIN pages without photos, $WITH with the Site Photos sheet"

# 3. An order keeps its own copy of the photo.
ORDER=$(api POST /api/public/orders "{\"job_slug\":\"ev-charger\",\"customer_email\":\"e2e-test@lilosgrowth.com\",\"tier\":\"instant_packet\",\"payload\":{$JOB,\"photos\":$PHOTOS}}")
[ "$(status)" = "200" ] || fail "order ($(status)): $ORDER"
TOKEN=$(echo "$ORDER" | field access_token)
pass "order $(echo "$ORDER" | field order_code)"
STATE=$(api GET "/api/orders/$TOKEN" | field status)
if [ "$STATE" = "pending_payment" ]; then
  ORDER_PAGES=$(api GET "/api/orders/$TOKEN/preview-pages" | pages)
  [ "$(status)" = "200" ] || fail "order preview ($(status))"
  [ "$ORDER_PAGES" -eq "$WITH" ] || fail "order preview has $ORDER_PAGES pages, expected $WITH"
  pass "order preview reads the order's own photo copy ($ORDER_PAGES pages)"
else
  SHEET=$(fetch "$URL/api/orders/$TOKEN/documents/site-photos" -s -o /dev/null -w '%{http_code} %{redirect_url}')
  [ "${SHEET%% *}" = "303" ] || fail "site-photos sheet download answered ${SHEET%% *}"
  curl -s -o "$WORK/sheet.pdf" "${SHEET#* }"
  [ "$(head -c 5 "$WORK/sheet.pdf")" = "%PDF-" ] || fail "the site-photos sheet isn't a PDF"
  pass "paid order ($STATE): the Site Photos sheet downloads from the stored packet"
fi
echo "ALL CHECKS PASSED"
