#!/usr/bin/env bash
# Copiado del backend Java. Uso con el .env de este proyecto:
#   set -a; . ./.env; set +a
#   GEOSERVER_PASSWORD="$APP_GEOSERVER_PASSWORD" PASSWORD_CARGAS="$APP_CARGA_GEOSERVER_PASSWORD" ./scripts/geoserver-init.sh
# =============================================================================
#  Inicializa GeoServer para el geoportal de aguajales: crea el workspace que
#  el backend usa para consultar las ortofotos.
#
#  Adaptado del script del proyecto guía (GeoPortal/scripts/geoserver-init.sh).
#  Cambios: workspace por defecto 'inictel' y verificación adicional de que el
#  servicio WMS responde, que es el que realmente usa este sistema.
#
#  Uso:
#    GEOSERVER_URL=http://localhost:8080/geoserver \
#    GEOSERVER_USER=admin GEOSERVER_PASSWORD=*** \
#    ./scripts/geoserver-init.sh
# =============================================================================
GEOSERVER_URL="${GEOSERVER_URL:-http://localhost:8080/geoserver}"
GEOSERVER_USER="${GEOSERVER_USER:-admin}"
GEOSERVER_PASSWORD="${GEOSERVER_PASSWORD:?Defina GEOSERVER_PASSWORD}"
WORKSPACE="${WORKSPACE:-inictel}"

# ---- Fase 5: workspace y credencial de las cargas anónimas ------------------
# Workspace SEPARADO del catálogo curado. La cuenta que publica las ortofotos
# subidas por desconocidos solo tiene permiso aquí, de modo que comprometer esa
# ruta no da acceso a las capas oficiales.
WORKSPACE_CARGAS="${WORKSPACE_CARGAS:-cargas}"
USUARIO_CARGAS="${USUARIO_CARGAS:-cargas_publicador}"
PASSWORD_CARGAS="${PASSWORD_CARGAS:-}"

# Las reglas de acceso de GeoServer se expresan sobre ROLES, nunca sobre nombres
# de usuario. Poner el usuario directamente en la regla no da error: crea una
# regla que no casa con nadie, de modo que el permiso simplemente no existe y el
# fallo aparece mucho después, como un 403 al publicar.
ROL_CARGAS="${ROL_CARGAS:-CARGAS}"

set -euo pipefail

# -----------------------------------------------------------------------------
#  `curl -s -o /dev/null` sale con código 0 aunque el servidor conteste 500, así
#  que encadenar `&& echo "hecho"` informa de un éxito que no ocurrió. Esta
#  función devuelve el código HTTP para poder comprobarlo de verdad.
# -----------------------------------------------------------------------------
peticion() {
  local metodo="$1"; local ruta="$2"; local cuerpo="${3:-}"
  if [ -n "$cuerpo" ]; then
    curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
      -X "$metodo" -H "Content-Type: application/json" -d "$cuerpo" "${GEOSERVER_URL}${ruta}"
  else
    curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
      -X "$metodo" "${GEOSERVER_URL}${ruta}"
  fi
}

echo "Esperando a que GeoServer responda en ${GEOSERVER_URL} ..."
for _ in $(seq 1 60); do
  code=$(curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
    "${GEOSERVER_URL}/rest/about/version.json" || true)
  [ "$code" = "200" ] && { echo "GeoServer listo."; break; }
  sleep 5
done

echo "Creando workspace '${WORKSPACE}' (si no existe)..."
code=$(curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
  -XPOST -H "Content-Type: application/json" \
  -d "{\"workspace\":{\"name\":\"${WORKSPACE}\"}}" \
  "${GEOSERVER_URL}/rest/workspaces")

case "$code" in
  201) echo "Workspace '${WORKSPACE}' creado." ;;
  409) echo "Workspace '${WORKSPACE}' ya existía (OK)." ;;
  *)   echo "ERROR: respuesta HTTP $code al crear el workspace." >&2; exit 1 ;;
esac

# =============================================================================
#  FASE 5 — Workspace de cargas anónimas y su credencial de mínimo privilegio
# =============================================================================
echo
echo "Creando workspace de cargas '${WORKSPACE_CARGAS}' (si no existe)..."
code=$(curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
  -XPOST -H "Content-Type: application/json" \
  -d "{\"workspace\":{\"name\":\"${WORKSPACE_CARGAS}\"}}" \
  "${GEOSERVER_URL}/rest/workspaces")

case "$code" in
  201) echo "Workspace '${WORKSPACE_CARGAS}' creado." ;;
  409) echo "Workspace '${WORKSPACE_CARGAS}' ya existía (OK)." ;;
  *)   echo "ERROR: respuesta HTTP $code al crear el workspace de cargas." >&2; exit 1 ;;
esac

if [ -n "${PASSWORD_CARGAS}" ]; then
  echo
  echo "Creando el usuario '${USUARIO_CARGAS}'..."
  code=$(curl -s -o /dev/null -w "%{http_code}" -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
    -XPOST -H "Content-Type: application/json" \
    -d "{\"user\":{\"userName\":\"${USUARIO_CARGAS}\",\"password\":\"${PASSWORD_CARGAS}\",\"enabled\":true}}" \
    "${GEOSERVER_URL}/rest/security/usergroup/users")

  case "$code" in
    201) echo "Usuario '${USUARIO_CARGAS}' creado." ;;
    *)   echo "AVISO: HTTP $code al crear el usuario (puede que ya existiera)." >&2 ;;
  esac

  # -------------------------------------------------------------------------
  #  El ROL. Las reglas de acceso se expresan sobre roles, así que sin este paso
  #  el usuario existe pero ninguna regla puede referirse a él.
  # -------------------------------------------------------------------------
  #  Al reejecutar, GeoServer contesta 404 a la creación de algo que ya existe.
  #  Por eso no se juzga por el código: se comprueba el ESTADO resultante, que
  #  es lo único que importa y lo único idempotente.
  echo "Creando el rol '${ROL_CARGAS}' y asignándoselo a '${USUARIO_CARGAS}'..."
  peticion POST "/rest/security/roles/role/${ROL_CARGAS}" > /dev/null
  peticion POST "/rest/security/roles/role/${ROL_CARGAS}/user/${USUARIO_CARGAS}" > /dev/null

  if curl -s -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
       "${GEOSERVER_URL}/rest/security/roles/user/${USUARIO_CARGAS}.json" \
       | grep -q "\"${ROL_CARGAS}\""; then
    echo "Rol '${ROL_CARGAS}' asignado."
  else
    echo "ERROR: '${USUARIO_CARGAS}' no tiene el rol '${ROL_CARGAS}'." >&2
    exit 1
  fi

  # -------------------------------------------------------------------------
  #  Reglas de CAPAS (layers.properties). Gobiernan WMS/WFS, no la API REST.
  #
  #  El cuerpo va como mapa JSON PLANO. Envolverlo en {"rules":{...}} —como
  #  hacía la versión anterior de este script— provoca un ClassCastException
  #  dentro de GeoServer y devuelve HTTP 500 sin aplicar nada.
  # -------------------------------------------------------------------------
  #  UNA REGLA POR PETICIÓN, y no las cuatro en un lote. GeoServer trata el
  #  cuerpo como un todo: POST devuelve 409 si YA EXISTE cualquiera de las
  #  reglas enviadas, y PUT devuelve 409 si FALTA cualquiera. Con un lote mixto
  #  —lo normal al reejecutar— ningún verbo puede tener éxito, y el paso se
  #  vuelve irrepetible. De una en una, cada regla cae siempre en uno de los dos
  #  casos y el conjunto converge al estado deseado.
  aplicar_regla_capa() {
    local recurso="$1" rol="$2" cuerpo code
    cuerpo="{\"${recurso}\":\"${rol}\"}"
    code=$(peticion POST /rest/security/acl/layers "$cuerpo")
    [ "$code" = "409" ] && code=$(peticion PUT /rest/security/acl/layers "$cuerpo")
    case "$code" in
      200|201) echo "  ${recurso} -> ${rol}" ;;
      *)       echo "ERROR: HTTP $code en la regla ${recurso}." >&2; return 1 ;;
    esac
  }

  echo "Aplicando reglas de acceso a capas..."
  aplicar_regla_capa "${WORKSPACE_CARGAS}.*.w" "${ROL_CARGAS}"
  aplicar_regla_capa "${WORKSPACE_CARGAS}.*.a" "${ROL_CARGAS}"
  aplicar_regla_capa "${WORKSPACE}.*.w"        "ADMIN"
  aplicar_regla_capa "${WORKSPACE}.*.a"        "ADMIN"

  # -------------------------------------------------------------------------
  #  Reglas de la API REST (rest.properties). SON UNA COSA DISTINTA de las
  #  anteriores, y son las que de verdad deciden si el backend puede publicar:
  #  publicar es un PUT a /rest/workspaces/.../file.geotiff, no una operación
  #  WMS. Con las reglas de capas puestas y estas no, la publicación da 403.
  #
  #  Este paso NO puede hacerse de forma fiable por la API, porque el orden de
  #  las reglas decide cuál se aplica (la PRIMERA que casa, no la más
  #  específica) y el endpoint escribe sobre un mapa, añadiendo al final. Por
  #  eso aquí solo se COMPRUEBA, y si falla se indica exactamente qué escribir.
  # -------------------------------------------------------------------------
  echo "Comprobando el acceso REST de '${USUARIO_CARGAS}'..."
  code=$(curl -s -o /dev/null -w "%{http_code}" -u "${USUARIO_CARGAS}:${PASSWORD_CARGAS}" \
    -XPOST -H "Content-Type: application/json" \
    -d "{\"coverageStore\":{\"name\":\"__comprobacion_acl\",\"type\":\"GeoTIFF\",\"enabled\":true,\"workspace\":\"${WORKSPACE_CARGAS}\"}}" \
    "${GEOSERVER_URL}/rest/workspaces/${WORKSPACE_CARGAS}/coveragestores")

  if [ "$code" = "201" ]; then
    curl -s -o /dev/null -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" -XDELETE \
      "${GEOSERVER_URL}/rest/workspaces/${WORKSPACE_CARGAS}/coveragestores/__comprobacion_acl?recurse=true"
    echo "Acceso REST correcto: '${USUARIO_CARGAS}' puede publicar en '${WORKSPACE_CARGAS}'."
  else
    cat >&2 <<AVISO

  ============================================================================
  FALTA UN PASO MANUAL: HTTP ${code} al intentar publicar como
  '${USUARIO_CARGAS}'. Mientras no se corrija, TODA subida de ortofoto fallará.

  Editar security/rest.properties del data_dir de GeoServer y dejarlo así,
  RESPETANDO EL ORDEN (se aplica la primera regla que casa):

    /rest/workspaces/${WORKSPACE_CARGAS}/coveragestores/**;GET,POST,PUT,DELETE=${ROL_CARGAS},ADMIN
    /**;GET=ADMIN
    /**;POST,DELETE,PUT=ADMIN

  Tres cosas que parecen detalles y no lo son:
    · la ruta lleva el prefijo /rest; sin él, el patrón no casa con nada;
    · la regla específica va ARRIBA, o no llega a evaluarse;
    · el patrón termina en /coveragestores/**, no en el workspace: con
      /${WORKSPACE_CARGAS}/** esta cuenta podría BORRAR EL WORKSPACE ENTERO.

  Con GeoServer en Docker:
    docker exec -i <contenedor> sh -c 'cat > /opt/geoserver/data_dir/security/rest.properties'
    docker restart <contenedor>
  ============================================================================

AVISO
  fi

  echo
  echo "Ponga estas variables en el .env del backend:"
  echo "  APP_CARGA_WORKSPACE=${WORKSPACE_CARGAS}"
  echo "  APP_CARGA_GEOSERVER_USER=${USUARIO_CARGAS}"
  echo "  APP_CARGA_GEOSERVER_PASSWORD=<la que acaba de definir>"
else
  echo
  echo "AVISO: no se definió PASSWORD_CARGAS, así que no se creó el usuario de" >&2
  echo "       publicación. En DESARROLLO puede reutilizarse la cuenta de" >&2
  echo "       administrador, pero en PRODUCCIÓN eso significa que una petición" >&2
  echo "       anónima acaba ejerciendo credenciales de administrador sobre" >&2
  echo "       GeoServer. Vuelva a ejecutar con:" >&2
  echo "         PASSWORD_CARGAS='...' ./scripts/geoserver-init.sh" >&2
fi

# -----------------------------------------------------------------------------
#  Verificación: listar las capas publicadas y su nombre real.
#  Estos son los valores que hay que registrar en la tabla capa_raster
#  (columnas workspace y nombre_capa). No se inventan: se leen de aquí.
# -----------------------------------------------------------------------------
echo
echo "Capas disponibles en el workspace '${WORKSPACE}':"
curl -s -u "${GEOSERVER_USER}:${GEOSERVER_PASSWORD}" \
  "${GEOSERVER_URL}/rest/workspaces/${WORKSPACE}/layers.json" \
  | grep -o '"name":"[^"]*"' || echo "  (ninguna todavía)"

echo
echo "Comprobando que el servicio WMS responde..."
code=$(curl -s -o /dev/null -w "%{http_code}" \
  "${GEOSERVER_URL}/wms?service=WMS&version=1.1.1&request=GetCapabilities")
[ "$code" = "200" ] && echo "WMS OK." || echo "AVISO: WMS devolvió HTTP $code" >&2

echo "Listo."
