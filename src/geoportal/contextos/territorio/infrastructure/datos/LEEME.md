# Límites administrativos del Perú

Los usa `DivisionPoliticaGeoJson` para decir en qué departamento y provincia
cae un proyecto. Se resuelven en local: el sistema funciona sin salida a
internet y no envía a terceros las coordenadas de cada proyecto.

| Archivo | Nivel | Origen | Licencia |
|---|---|---|---|
| `peru-departamentos.geojson.gz` | Departamentos (ADM1, 26 unidades) | geoBoundaries `gbOpen/PER/ADM1`, de Wikimedia Commons (2008) | Dominio público |
| `peru-provincias.geojson.gz` | Provincias (ADM2, 196 unidades) | geoBoundaries `gbOpen/PER/ADM2`, del Instituto Geográfico Nacional (IGN) y OCHA ROLAC (2020) | CC BY 3.0 IGO: exige atribución |

Atribución que debe acompañar a cualquier uso de los datos de provincias:
«Límites provinciales: Instituto Geográfico Nacional del Perú y OCHA ROLAC, vía
geoBoundaries (CC BY 3.0 IGO)». El resumen del proyecto la muestra junto a la
ubicación.

## Cómo se prepararon

A partir de los archivos `*_simplified.geojson` de geoBoundaries:

- se conserva solo la propiedad `shapeName`;
- las coordenadas se redondean a cinco decimales (≈ 1 m);
- se comprimen con gzip.

Para regenerarlos basta repetir esos tres pasos sobre una versión más reciente.
El nivel distrital no está incluido: geoBoundaries no lo publica para el Perú
con licencia abierta, y el conjunto del IGN en HDX (CC BY-IGO) pesa 45 MB y
habría que simplificarlo antes de empaquetarlo.
