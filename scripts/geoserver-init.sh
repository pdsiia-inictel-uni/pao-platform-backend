#!/usr/bin/env bash
# =============================================================================
#  Initializes GeoServer for the aguajal geoportal: the workspace of the curated
#  catalog (default 'inictel').
#
#  Usage with the .env of this project:
#    set -a; . ./.env; set +a
#    GEOSERVER_PASSWORD="$APP_GEOSERVER_PASSWORD" ./scripts/geoserver-init.sh
# =============================================================================
GEOSERVER_URL="${GEOSERVER_URL:-http://localhost:8080/geoserver}"
GEOSERVER_USER="${GEOSERVER_USER:-admin}"
GEOSERVER_PASSWORD="${GEOSERVER_PASSWORD:?Define GEOSERVER_PASSWORD}"
WORKSPACE="${WORKSPACE:-inictel}"

set -euo pipefail

# -----------------------------------------------------------------------------
#  `curl -s -o /dev/null` exits with code 0 even when the server answers 500, so
#  chaining `&& echo "done"` reports a success that did not happen. This
#  function returns the HTTP code so it can really be checked.
# -----------------------------------------------------------------------------
request() {
  local method="$1"; local path="$2"; local body="${3:-}"
  if [ -n "$body" ]; then
    curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
      -X "$method" -H "Content-Type: application/json" -d "$body" "${GEOSERVER_URL}${path}"
  else
    curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
      -X "$method" "${GEOSERVER_URL}${path}"
  fi
}

create_workspace() {
  local name="$1" code
  code=$(request POST /rest/workspaces "{\"workspace\":{\"name\":\"${name}\"}}")
  case "$code" in
    201) echo "Workspace '${name}' created." ;;
    409) echo "Workspace '${name}' already existed (OK)." ;;
    *)   echo "ERROR: HTTP $code when creating workspace '${name}'." >&2; exit 1 ;;
  esac
}

echo "Waiting for GeoServer to answer at ${GEOSERVER_URL} ..."
for _ in $(seq 1 60); do
  code=$(curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
    "${GEOSERVER_URL}/rest/about/version.json" || true)
  [ "$code" = "200" ] && { echo "GeoServer ready."; break; }
  sleep 5
done

create_workspace "${WORKSPACE}"

# -----------------------------------------------------------------------------
#  Check: list the published layers and their real name. These are the values
#  to register in the raster_layers table (columns workspace and layer_name).
#  They are not invented: they are read from here.
# -----------------------------------------------------------------------------
echo
echo "Layers available in workspace '${WORKSPACE}':"
curl -s -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
  "${GEOSERVER_URL}/rest/workspaces/${WORKSPACE}/layers.json" \
  | grep -o '"name":"[^"]*"' || echo "  (none yet)"

echo
echo "Checking that the WMS service answers..."
code=$(curl -s -o /dev/null -w "%{http_code}" \
  "${GEOSERVER_URL}/wms?service=WMS&version=1.1.1&request=GetCapabilities")
[ "$code" = "200" ] && echo "WMS OK." || echo "WARNING: WMS returned HTTP $code" >&2

echo "Done."
