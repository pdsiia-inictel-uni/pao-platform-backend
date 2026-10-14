#!/usr/bin/env bash
# =============================================================================
#  Initializes GeoServer for the aguajal geoportal:
#    · the workspace of the curated catalog (default 'inictel');
#    · the workspace of the uploaded layers (default 'uploads') and its least
#      privilege publishing account.
#
#  Usage with the .env of this project:
#    set -a; . ./.env; set +a
#    GEOSERVER_PASSWORD="$APP_GEOSERVER_PASSWORD" \
#    UPLOADS_PASSWORD="$APP_UPLOAD_GEOSERVER_PASSWORD" ./scripts/geoserver-init.sh
# =============================================================================
GEOSERVER_URL="${GEOSERVER_URL:-http://localhost:8080/geoserver}"
GEOSERVER_USER="${GEOSERVER_USER:-admin}"
GEOSERVER_PASSWORD="${GEOSERVER_PASSWORD:?Define GEOSERVER_PASSWORD}"
WORKSPACE="${WORKSPACE:-inictel}"

# ---- Workspace and credential of the anonymous uploads -----------------------
# A workspace SEPARATE from the curated catalog. The account that publishes the
# orthophotos uploaded by strangers only has permission here, so compromising
# that path gives no access to the official layers.
UPLOADS_WORKSPACE="${UPLOADS_WORKSPACE:-uploads}"
UPLOADS_USER="${UPLOADS_USER:-uploads_publisher}"
UPLOADS_PASSWORD="${UPLOADS_PASSWORD:-}"

# GeoServer access rules are expressed over ROLES, never over user names.
# Putting the user directly in the rule gives no error: it creates a rule that
# matches nobody, so the permission simply does not exist and the failure shows
# up much later, as a 403 when publishing.
UPLOADS_ROLE="${UPLOADS_ROLE:-UPLOADS}"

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
echo
create_workspace "${UPLOADS_WORKSPACE}"

if [ -n "${UPLOADS_PASSWORD}" ]; then
  echo
  echo "Creating user '${UPLOADS_USER}'..."
  code=$(request POST /rest/security/usergroup/users \
    "{\"user\":{\"userName\":\"${UPLOADS_USER}\",\"password\":\"${UPLOADS_PASSWORD}\",\"enabled\":true}}")
  case "$code" in
    201) echo "User '${UPLOADS_USER}' created." ;;
    *)   echo "WARNING: HTTP $code when creating the user (it may already exist)." >&2 ;;
  esac

  # -------------------------------------------------------------------------
  #  The ROLE. Access rules are expressed over roles, so without this step the
  #  user exists but no rule can refer to it.
  #
  #  When re-run, GeoServer answers 404 to the creation of something that
  #  already exists. So the code is not judged: the resulting STATE is checked,
  #  which is the only thing that matters and the only idempotent one.
  # -------------------------------------------------------------------------
  echo "Creating role '${UPLOADS_ROLE}' and assigning it to '${UPLOADS_USER}'..."
  request POST "/rest/security/roles/role/${UPLOADS_ROLE}" > /dev/null
  request POST "/rest/security/roles/role/${UPLOADS_ROLE}/user/${UPLOADS_USER}" > /dev/null

  if curl -s -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
       "${GEOSERVER_URL}/rest/security/roles/user/${UPLOADS_USER}.json" \
       | grep -q "\"${UPLOADS_ROLE}\""; then
    echo "Role '${UPLOADS_ROLE}' assigned."
  else
    echo "ERROR: '${UPLOADS_USER}' does not have role '${UPLOADS_ROLE}'." >&2
    exit 1
  fi

  # -------------------------------------------------------------------------
  #  LAYER rules (layers.properties). They govern WMS/WFS, not the REST API.
  #
  #  The body goes as a FLAT JSON map: wrapping it in {"rules":{...}} causes a
  #  ClassCastException inside GeoServer and returns HTTP 500 applying nothing.
  #
  #  ONE RULE PER REQUEST, not all of them in a batch. GeoServer treats the body
  #  as a whole: POST returns 409 if ANY of the rules already exists, and PUT
  #  returns 409 if ANY is missing. With a mixed batch —the normal case when
  #  re-running— no verb can succeed. One by one, every rule always falls in one
  #  of the two cases and the whole converges to the desired state.
  # -------------------------------------------------------------------------
  apply_layer_rule() {
    local resource="$1" role="$2" body code
    body="{\"${resource}\":\"${role}\"}"
    code=$(request POST /rest/security/acl/layers "$body")
    [ "$code" = "409" ] && code=$(request PUT /rest/security/acl/layers "$body")
    case "$code" in
      200|201) echo "  ${resource} -> ${role}" ;;
      *)       echo "ERROR: HTTP $code in rule ${resource}." >&2; return 1 ;;
    esac
  }

  echo "Applying layer access rules..."
  apply_layer_rule "${UPLOADS_WORKSPACE}.*.w" "${UPLOADS_ROLE}"
  apply_layer_rule "${UPLOADS_WORKSPACE}.*.a" "${UPLOADS_ROLE}"
  apply_layer_rule "${WORKSPACE}.*.w"         "ADMIN"
  apply_layer_rule "${WORKSPACE}.*.a"         "ADMIN"

  # -------------------------------------------------------------------------
  #  REST API rules (rest.properties). They ARE A DIFFERENT THING from the ones
  #  above, and they are the ones that really decide whether the backend can
  #  publish: publishing is a PUT to /rest/workspaces/.../file.geotiff, not a WMS
  #  operation. With the layer rules in place and not these, publishing gives 403.
  #
  #  This step CANNOT be done reliably through the API, because the order of the
  #  rules decides which one applies (the FIRST that matches, not the most
  #  specific one) and the endpoint writes over a map, appending at the end. So
  #  here it is only CHECKED, and if it fails exactly what to write is shown.
  # -------------------------------------------------------------------------
  echo "Checking the REST access of '${UPLOADS_USER}'..."
  code=$(curl -s -o /dev/null -w "%{http_code}" -u "${UPLOADS_USER}:${UPLOADS_PASSWORD}" \
    -XPOST -H "Content-Type: application/json" \
    -d "{\"coverageStore\":{\"name\":\"__acl_check\",\"type\":\"GeoTIFF\",\"enabled\":true,\"workspace\":\"${UPLOADS_WORKSPACE}\"}}" \
    "${GEOSERVER_URL}/rest/workspaces/${UPLOADS_WORKSPACE}/coveragestores")

  if [ "$code" = "201" ]; then
    request DELETE "/rest/workspaces/${UPLOADS_WORKSPACE}/coveragestores/__acl_check?recurse=true" > /dev/null
    echo "REST access correct: '${UPLOADS_USER}' can publish in '${UPLOADS_WORKSPACE}'."
  else
    cat >&2 <<NOTICE

  ============================================================================
  A MANUAL STEP IS MISSING: HTTP ${code} when trying to publish as
  '${UPLOADS_USER}'. Until it is fixed, EVERY orthophoto upload will fail.

  Edit security/rest.properties of the GeoServer data_dir and leave it like
  this, RESPECTING THE ORDER (the first matching rule applies):

    /rest/workspaces/${UPLOADS_WORKSPACE}/coveragestores/**;GET,POST,PUT,DELETE=${UPLOADS_ROLE},ADMIN
    /**;GET=ADMIN
    /**;POST,DELETE,PUT=ADMIN

  Three things that look like details and are not:
    · the path has the /rest prefix; without it, the pattern matches nothing;
    · the specific rule goes ON TOP, or it is never evaluated;
    · the pattern ends in /coveragestores/**, not in the workspace: with
      /${UPLOADS_WORKSPACE}/** this account could DELETE THE WHOLE WORKSPACE.

  With GeoServer in Docker (the file is only read at startup):
    docker exec -i <container> sh -c 'cat > /opt/geoserver_data/security/rest.properties'
    docker restart <container>
  ============================================================================

NOTICE
  fi

  echo
  echo "Put these variables in the .env of the backend:"
  echo "  APP_UPLOAD_WORKSPACE=${UPLOADS_WORKSPACE}"
  echo "  APP_UPLOAD_GEOSERVER_USER=${UPLOADS_USER}"
  echo "  APP_UPLOAD_GEOSERVER_PASSWORD=<the one you just defined>"
else
  echo
  echo "WARNING: UPLOADS_PASSWORD was not defined, so the publishing user was" >&2
  echo "         not created. In DEVELOPMENT the administrator account can be" >&2
  echo "         reused, but in PRODUCTION that means an anonymous request ends" >&2
  echo "         up using administrator credentials on GeoServer. Run again with:" >&2
  echo "           UPLOADS_PASSWORD='...' ./scripts/geoserver-init.sh" >&2
fi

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
