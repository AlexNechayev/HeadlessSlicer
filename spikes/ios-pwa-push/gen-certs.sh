#!/usr/bin/env bash
# Generate a private local root CA and a server certificate for the
# HS-05 iOS PWA push spike.
#
#   ./gen-certs.sh                       # hostname print.lan, LAN IP auto-detected
#   ./gen-certs.sh --host print.lan --ip 192.168.1.20
#   HS_HOSTNAME=printer.home ./gen-certs.sh
#
# Outputs (all git-ignored):
#   pki/rootCA.pem, pki/rootCA-key.pem     the CA (mkcert CAROOT). Keep the key private.
#   certs/server.crt, certs/server.key     server cert + key used by server.py
#   certs/HeadlessSlicer-LocalCA.crt       CA certificate (PEM) to AirDrop to the iPhone
#   certs/HeadlessSlicer-LocalCA.cer       same CA certificate, DER-encoded (alternative)
#
# Safety: this script NEVER runs `mkcert -install` and never touches the
# keychain / system trust store of the machine it runs on. CAROOT is forced to
# the spike's own pki/ folder. Re-running reuses the existing CA and only
# re-issues the server certificate. To start over with a new CA: rm -rf pki certs
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
host="${HS_HOSTNAME:-print.lan}"
ip="${HS_LAN_IP:-}"
extra=()

usage() {
  sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
  echo "Options: --host NAME  --ip ADDR  --extra NAME_OR_IP (repeatable)  -h"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) host="$2"; shift 2 ;;
    --ip) ip="$2"; shift 2 ;;
    --extra) extra+=("$2"); shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

command -v mkcert >/dev/null || { echo "mkcert not found (brew install mkcert)" >&2; exit 1; }
command -v openssl >/dev/null || { echo "openssl not found" >&2; exit 1; }

detect_lan_ip() {
  local iface addr
  if [[ "$(uname)" == "Darwin" ]]; then
    iface="$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')"
    [[ -n "$iface" ]] && addr="$(ipconfig getifaddr "$iface" 2>/dev/null || true)"
    if [[ -z "${addr:-}" ]]; then
      for iface in en0 en1 en2; do
        addr="$(ipconfig getifaddr "$iface" 2>/dev/null || true)"
        [[ -n "$addr" ]] && break
      done
    fi
  else
    addr="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
    [[ -z "$addr" ]] && addr="$(hostname -I 2>/dev/null | awk '{print $1}')"
  fi
  echo "${addr:-}"
}

[[ -z "$ip" ]] && ip="$(detect_lan_ip)"
if [[ -z "$ip" ]]; then
  echo "warning: could not detect the LAN IP; pass --ip ADDR to include it as a SAN" >&2
fi

# Bonjour name of this machine (e.g. My-Mac.local). iPhones resolve
# *.local names natively, so this works without any DNS entry.
mdns=""
if [[ "$(uname)" == "Darwin" ]]; then
  mdns="$(scutil --get LocalHostName 2>/dev/null || true)"
  [[ -n "$mdns" ]] && mdns="${mdns}.local"
fi

names=("$host")
[[ -n "$ip" ]] && names+=("$ip")
[[ -n "$mdns" ]] && names+=("$mdns")
names+=(localhost 127.0.0.1 ::1)
[[ ${#extra[@]} -gt 0 ]] && names+=("${extra[@]}")

mkdir -p "$here/pki" "$here/certs"
chmod 700 "$here/pki"

# Force mkcert to use the spike-local CA, never the user's default CAROOT.
export CAROOT="$here/pki"
# Make sure nothing in the environment asks mkcert to touch trust stores.
unset TRUST_STORES

echo "==> CAROOT=$CAROOT (spike-local; NOT installed in this Mac's trust store)"
if [[ ! -f "$CAROOT/rootCA.pem" ]]; then
  echo "==> creating a new local root CA"
else
  echo "==> reusing existing local root CA"
fi
echo "==> issuing server certificate for: ${names[*]}"

# mkcert creates the CA on first use. It prints a note that the CA is not
# installed in the system trust store: that is intended.
mkcert \
  -cert-file "$here/certs/server.crt" \
  -key-file "$here/certs/server.key" \
  "${names[@]}"

chmod 600 "$here/certs/server.key" "$CAROOT/rootCA-key.pem"

cp "$CAROOT/rootCA.pem" "$here/certs/HeadlessSlicer-LocalCA.crt"
openssl x509 -in "$CAROOT/rootCA.pem" -outform der -out "$here/certs/HeadlessSlicer-LocalCA.cer"

echo
echo "==> verifying server certificate against the local CA"
openssl verify -CAfile "$CAROOT/rootCA.pem" "$here/certs/server.crt"

echo
echo "==> server certificate"
openssl x509 -in "$here/certs/server.crt" -noout -subject -issuer -startdate -enddate \
  -ext subjectAltName,extendedKeyUsage
echo
echo "==> root CA (compare this fingerprint on the iPhone: profile > More Details)"
openssl x509 -in "$CAROOT/rootCA.pem" -noout -subject -enddate -fingerprint -sha256

cat <<EOF

Done. Next steps:
  * AirDrop certs/HeadlessSlicer-LocalCA.crt to the iPhone (see IPHONE-TEST.md).
  * Start the server:   uv run server.py --port 8443
  * Open on the iPhone: https://$host:8443   (or https://${ip:-<LAN-IP>}:8443${mdns:+, or https://$mdns:8443})
EOF
