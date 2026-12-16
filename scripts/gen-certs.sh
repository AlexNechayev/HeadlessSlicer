#!/usr/bin/env bash
# Create a private local root CA and a server certificate for HeadlessSlicer's HTTPS.
#
#   scripts/gen-certs.sh                                  # print.lan
#   scripts/gen-certs.sh --host printer.home --ip 192.168.1.20
#   scripts/gen-certs.sh --force                          # new CA and new certificate
#   HS_HOSTNAME=printer.home HS_LAN_IP=192.168.1.20 scripts/gen-certs.sh
#
# Options: --host NAME  --ip ADDR  --extra NAME_OR_IP (repeatable)  --force  -h
#
# Output (everything under certs/, which is git-ignored; HS_CERTS_DIR overrides it):
#   certs/ca/rootCA.pem, rootCA-key.pem     the CA (mkcert CAROOT). Keep the key private.
#   certs/server/server.crt, server.key     what Caddy serves (the only folder mounted
#                                           into a container, read-only)
#   certs/export/HeadlessSlicer-LocalCA.crt root CA (PEM) to AirDrop to the iPhone
#   certs/export/HeadlessSlicer-LocalCA.cer same CA, DER-encoded
#
# Safety: this script NEVER runs `mkcert -install` and never touches this machine's
# keychain or trust store: CAROOT is forced into certs/ca.
#
# Idempotent: an existing CA is kept (only --force replaces it, which invalidates the
# profile on every phone). The server certificate is re-issued only when it is missing,
# the names changed, it expires within 30 days, or --force is given.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
certs="${HS_CERTS_DIR:-$root/certs}"
host="${HS_HOSTNAME:-print.lan}"
ip="${HS_LAN_IP:-}"
extra=()
force=0
max_days=825   # Apple rejects TLS server certificates valid for longer

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) host="${2:?--host needs a name}"; shift 2 ;;
    --ip) ip="${2:?--ip needs an address}"; shift 2 ;;
    --extra) extra+=("${2:?--extra needs a value}"); shift 2 ;;
    --force) force=1; shift ;;
    -h|--help) sed -n '2,/^set -/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $1 (see --help)" >&2; exit 2 ;;
  esac
done

command -v mkcert >/dev/null || { echo "mkcert not found (macOS: brew install mkcert; Linux: see https://github.com/FiloSottile/mkcert)" >&2; exit 1; }
command -v openssl >/dev/null || { echo "openssl not found" >&2; exit 1; }

names=("$host")
[[ -n "$ip" ]] && names+=("$ip")
names+=(localhost 127.0.0.1 ::1)
[[ ${#extra[@]} -gt 0 ]] && names+=("${extra[@]}")

ca="$certs/ca" srv="$certs/server" exp="$certs/export"
mkdir -p "$ca" "$srv" "$exp"
chmod 700 "$ca"

# Force mkcert to the project-local CA, and keep it away from any trust store.
export CAROOT="$ca"
unset TRUST_STORES

if [[ $force -eq 1 ]]; then
  rm -f "$ca/rootCA.pem" "$ca/rootCA-key.pem" "$srv/server.crt" "$srv/server.key" "$srv/names.txt"
fi

if [[ -f "$ca/rootCA.pem" && -f "$ca/rootCA-key.pem" ]]; then
  echo "==> reusing the existing local root CA in $ca"
  new_ca=0
else
  echo "==> creating a new local root CA in $ca (not installed anywhere on this machine)"
  new_ca=1
fi

want="${names[*]}"
reissue=1
if [[ $new_ca -eq 0 && -f "$srv/server.crt" && -f "$srv/server.key" && -f "$srv/names.txt" \
      && "$(cat "$srv/names.txt")" == "$want" ]] \
   && openssl x509 -in "$srv/server.crt" -noout -checkend $((30 * 86400)) >/dev/null 2>&1 \
   && openssl verify -CAfile "$ca/rootCA.pem" "$srv/server.crt" >/dev/null 2>&1; then
  reissue=0
fi

if [[ $reissue -eq 1 ]]; then
  echo "==> issuing the server certificate for: $want"
  # mkcert prints that the CA is not in the system trust store: that is intended.
  mkcert -cert-file "$srv/server.crt" -key-file "$srv/server.key" "${names[@]}"
  printf '%s' "$want" > "$srv/names.txt"
else
  echo "==> server certificate is current for: $want (use --force to replace it)"
fi
chmod 600 "$ca/rootCA-key.pem" "$srv/server.key"

cp "$ca/rootCA.pem" "$exp/HeadlessSlicer-LocalCA.crt"
openssl x509 -in "$ca/rootCA.pem" -outform der -out "$exp/HeadlessSlicer-LocalCA.cer"

# Validity check: Apple rejects server certificates valid for more than 825 days.
not_after="$(openssl x509 -in "$srv/server.crt" -noout -enddate | cut -d= -f2)"
not_before="$(openssl x509 -in "$srv/server.crt" -noout -startdate | cut -d= -f2)"
to_epoch() { date -j -f "%b %e %T %Y %Z" "$1" +%s 2>/dev/null || date -d "$1" +%s; }
days=$(( ($(to_epoch "$not_after") - $(to_epoch "$not_before")) / 86400 ))
if [[ $days -gt $max_days ]]; then
  echo "error: certificate is valid for $days days, more than the $max_days iOS accepts" >&2
  exit 1
fi

echo
echo "==> server certificate (valid $days days, limit $max_days)"
openssl verify -CAfile "$ca/rootCA.pem" "$srv/server.crt"
openssl x509 -in "$srv/server.crt" -noout -subject -issuer -startdate -enddate -ext subjectAltName
echo
echo "==> root CA SHA-256 fingerprint (compare it on the iPhone: profile > More Details)"
openssl x509 -in "$ca/rootCA.pem" -noout -fingerprint -sha256

cat <<MSG

Done.
  * AirDrop $exp/HeadlessSlicer-LocalCA.crt to the iPhone, then install and trust it
    (docs/setup/https.md).
  * Point DNS: $host -> the Docker host's IP.
  * Start the stack: make up   ->  https://$host
MSG
