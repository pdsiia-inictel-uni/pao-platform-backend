# Administrative boundaries of Peru

`GeoJsonPoliticalDivision` uses them to tell in which department and province a
project lies. They are resolved locally: the system works without internet
access and does not send the coordinates of each project to third parties.

| File | Level | Origin | License |
|---|---|---|---|
| `peru-departments.geojson.gz` | Departments (ADM1, 26 units) | geoBoundaries `gbOpen/PER/ADM1`, from Wikimedia Commons (2008) | Public domain |
| `peru-provinces.geojson.gz` | Provinces (ADM2, 196 units) | geoBoundaries `gbOpen/PER/ADM2`, from the Instituto Geográfico Nacional (IGN) and OCHA ROLAC (2020) | CC BY 3.0 IGO: attribution required |

Attribution that must accompany any use of the province data: «Provincial
boundaries: Instituto Geográfico Nacional del Perú and OCHA ROLAC, via
geoBoundaries (CC BY 3.0 IGO)». The project summary shows it next to the location
(message `territory.attribution`).

## How they were prepared

From the `*_simplified.geojson` files of geoBoundaries:

- only the `shapeName` property is kept;
- coordinates are rounded to five decimals (≈ 1 m);
- they are compressed with gzip.

To regenerate them, repeat those three steps over a newer release. The district
level is not included: geoBoundaries does not publish it for Peru under an open
license, and the IGN dataset on HDX (CC BY-IGO) weighs 45 MB and would have to be
simplified before packaging it.
