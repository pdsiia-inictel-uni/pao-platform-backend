"""Vector KML: recognition, safe reading (XXE, SSRF, XSS, bombs) and admission policy."""

from __future__ import annotations

import codecs
import io

import pytest
from defusedxml import ElementTree as SafeXml

from geoportal.vectors.domain.exceptions import VectorQuotaExceeded, VectorRejected
from geoportal.vectors.domain.model.value_objects import (
    Bounds,
    GeometryFamily,
    VectorLimits,
    is_kml,
)
from geoportal.vectors.domain.services import VectorPolicy
from geoportal.vectors.infrastructure.kml.reader import SafeKmlReader, _Reading, plain_text

LIMITS = VectorLimits(max_size_bytes=1024 * 1024, max_features=100, max_vertices=10_000,
                      max_uploads_per_source=3)
NS = 'xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2"'


def kml(body: str, *, declaration: bool = True) -> bytes:
    prolog = '<?xml version="1.0" encoding="UTF-8"?>\n' if declaration else ""
    return f"{prolog}<kml {NS}><Document>{body}</Document></kml>".encode()


def placemark(geometry: str, name: str = "", extra: str = "") -> str:
    return f"<Placemark>{f'<name>{name}</name>' if name else ''}{extra}{geometry}</Placemark>"


def point(lon: float, lat: float) -> str:
    return f"<Point><coordinates>{lon},{lat},0</coordinates></Point>"


def square(x: float = -74.5, y: float = -4.6, side: float = 0.1, closed: bool = True) -> str:
    ring = [(x, y), (x + side, y), (x + side, y + side), (x, y + side)]
    if closed:
        ring.append(ring[0])
    coordinates = " ".join(f"{a},{b},0" for a, b in ring)
    return ("<Polygon><outerBoundaryIs><LinearRing><coordinates>"
            f"{coordinates}</coordinates></LinearRing></outerBoundaryIs></Polygon>")


def read(content: bytes, limits: VectorLimits = LIMITS):
    return SafeKmlReader().read(content, limits)


class TestRecognition:
    def test_by_root_element(self):
        assert is_kml(kml(""))
        assert is_kml(kml("", declaration=False))
        assert is_kml(codecs.BOM_UTF8 + kml(""))
        assert is_kml("<kml xmlns='x'/>".encode("utf-16"))
        assert is_kml(b'<?xml version="1.0"?>\n<!-- exported -->\n<kml:kml xmlns:kml="x"/>')
        # A DOCTYPE is recognized as KML so the reader rejects it with its own message.
        assert is_kml(b'<?xml version="1.0"?><!DOCTYPE kml [<!ENTITY a "b">]><kml/>')

    def test_other_xml_and_binaries_are_not_kml(self):
        assert not is_kml(b'<?xml version="1.0"?><gpx version="1.1"/>')
        assert not is_kml(b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        assert not is_kml(b"<kmlx/>")
        assert not is_kml(b"PK\x03\x04 a kmz")
        assert not is_kml(b"II*\x00 a tiff")
        assert not is_kml(b"")


class TestReading:
    def test_points_lines_polygons_and_attributes(self):
        content = read(kml(
            placemark(square(), "Parcela 1",
                      "<ExtendedData><Data name='area_ha'><value>12.5</value></Data>"
                      "<SchemaData><SimpleData name='code'>P-01</SimpleData></SchemaData>"
                      "</ExtendedData>")
            + placemark(point(-74.45, -4.55), "Pozo")
            + placemark("<LineString><coordinates>-74.5,-4.6 -74.4,-4.5</coordinates></LineString>")
            + "<Folder><Folder>" + placemark(point(-74.41, -4.51)) + "</Folder></Folder>"))
        features = content.features
        assert len(features) == 4 and content.vertices == 5 + 1 + 2 + 1
        assert features[0].geometry["type"] == "Polygon" and features[0].name == "Parcela 1"
        assert dict(features[0].attributes) == {"area_ha": "12.5", "code": "P-01"}
        assert features[1].families == {GeometryFamily.POINT}
        assert features[2].families == {GeometryFamily.LINE}
        assert content.count(GeometryFamily.POINT) == 2
        assert content.bounds == Bounds(-74.5, -4.6, -74.4, -4.5)

    def test_multigeometry_and_tracks(self):
        content = read(kml(
            placemark("<MultiGeometry>" + square() + square(-74.3) + "</MultiGeometry>")
            + placemark("<MultiGeometry>" + point(-74, -4) + "<LineString><coordinates>"
                        "-74,-4 -74.1,-4.1</coordinates></LineString></MultiGeometry>")
            + placemark("<gx:Track><gx:coord>-74 -4 120</gx:coord>"
                        "<gx:coord>-74.1 -4.1 130</gx:coord></gx:Track>")))
        kinds = [f.geometry["type"] for f in content.features]
        assert kinds == ["MultiPolygon", "GeometryCollection", "LineString"]
        assert content.features[1].families == {GeometryFamily.POINT, GeometryFamily.LINE}

    def test_altitude_is_dropped(self):
        geometry = read(kml(placemark(point(-74.45, -4.55)))).features[0].geometry
        assert tuple(geometry["coordinates"]) == (-74.45, -4.55)

    def test_html_becomes_plain_text(self):
        description = ("<description><![CDATA[<p>Área <b>norte</b></p><script>alert(1)</script>"
                       "<img src=x onerror=alert(2)>visitada &amp; medida]]></description>")
        feature = read(kml(placemark(point(-74, -4), "Plot <b>7</b>", description))).features[0]
        assert feature.name == "Plot 7"
        assert feature.description == "Área norte\nvisitada & medida"
        assert "<" not in feature.description and "alert" not in feature.description

    def test_unclosed_ring_is_closed_and_bow_tie_repaired(self):
        bow_tie = ("<Polygon><outerBoundaryIs><LinearRing><coordinates>"
                   "0,0 1,1 1,0 0,1 0,0</coordinates></LinearRing></outerBoundaryIs></Polygon>")
        content = read(kml(placemark(square(closed=False)) + placemark(bow_tie)))
        assert content.closed_rings == 1 and content.repaired == 1
        assert len(content.features) == 2

    def test_ignored_elements_are_counted_not_followed(self):
        content = read(kml(
            "<NetworkLink><Link><href>http://169.254.169.254/latest/</href></Link></NetworkLink>"
            "<GroundOverlay><Icon><href>http://example.com/x.png</href></Icon></GroundOverlay>"
            + placemark("<Model><Link><href>http://example.com/m.dae</href></Link></Model>")
            + placemark("", "no geometry")
            + placemark(point(-74, -4))))
        assert len(content.features) == 1
        assert content.ignored == {"NetworkLink": 1, "Overlay": 1, "Model": 1, "Empty": 1}

    def test_attributes_are_capped(self):
        data = "".join(f"<Data name='a{i}'><value>{i}</value></Data>" for i in range(60))
        content = read(kml(placemark(point(-74, -4), "", f"<ExtendedData>{data}</ExtendedData>")))
        assert len(content.features[0].attributes) == LIMITS.max_attributes
        assert content.truncated_attributes == 1

    def test_plain_text_caps_length_and_control_characters(self):
        assert plain_text("a\x01b" + "c" * 20, 10) == "abccccccc…"
        assert plain_text("   ", 10) is None


class TestDefenses:
    def test_xxe_is_rejected(self):
        hostile = (b'<?xml version="1.0"?><!DOCTYPE kml [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                   b'<kml><Document><Placemark><name>&x;</name></Placemark></Document></kml>')
        with pytest.raises(VectorRejected) as error:
            read(hostile)
        assert error.value.code == "kml.dtd-forbidden"

    def test_billion_laughs_is_rejected(self):
        hostile = (b'<?xml version="1.0"?><!DOCTYPE kml [<!ENTITY a "aaaaaaaaaa">'
                   b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><kml>&b;</kml>')
        with pytest.raises(VectorRejected) as error:
            read(hostile)
        assert error.value.code == "kml.dtd-forbidden"

    @pytest.mark.parametrize("content, code", [
        (b"<kml><Document><Placemark>", "kml.invalid-xml"),
        (b"<gpx/>", "kml.not-kml"),
        (kml(placemark("<Point><coordinates>abc,def</coordinates></Point>")),
         "kml.coordinates-invalid"),
        (kml(placemark("<Point><coordinates>-4.6</coordinates></Point>")),
         "kml.coordinates-invalid"),
        (kml(placemark(point(-74, -95))), "kml.coordinates-out-of-range"),
        (kml(placemark("<Point><coordinates>nan,0</coordinates></Point>")),
         "kml.coordinates-out-of-range"),
    ])
    def test_unusable_content(self, content, code):
        with pytest.raises(VectorRejected) as error:
            read(content)
        assert error.value.code == code

    def test_limits_stop_the_reading(self):
        small = VectorLimits(1024 * 1024, max_features=2, max_vertices=6,
                             max_uploads_per_source=1, max_depth=8)
        with pytest.raises(VectorRejected) as error:
            read(kml(placemark(point(-74, -4)) * 3), small)
        assert error.value.code == "kml.too-many-features"
        with pytest.raises(VectorRejected) as error:
            read(kml(placemark(square()) + placemark(square())), small)
        assert error.value.code == "kml.too-many-vertices"
        with pytest.raises(VectorRejected) as error:
            read(kml("<Folder>" * 10 + "</Folder>" * 10), small)
        assert error.value.code == "kml.too-deep"

    def test_processed_elements_are_released(self):
        reading = _Reading(VectorLimits(4 * 1024 * 1024, max_features=10_000,
                                        max_vertices=10_000, max_uploads_per_source=1))
        largest = 0
        body = ("<Folder><name>x</name></Folder>" + placemark(point(-74, -4))) * 8000
        for event, element in SafeXml.iterparse(io.BytesIO(kml(body)), events=("start", "end"),
                                                forbid_dtd=True):
            if event == "start":
                reading.start(element)
            else:
                reading.end(element)
                if len(reading.stack) >= 2:
                    largest = max(largest, len(reading.stack[1]))
        assert largest < 1000
        assert len(reading.result().features) == 8000


class TestPolicy:
    policy = VectorPolicy(LIMITS)

    def test_size_and_quota(self):
        with pytest.raises(VectorRejected):
            self.policy.require_admissible_size(0)
        with pytest.raises(VectorRejected) as error:
            self.policy.require_admissible_size(LIMITS.max_size_bytes + 1)
        assert error.value.params == {"max_mb": 1}
        with pytest.raises(VectorQuotaExceeded):
            self.policy.require_quota(3)

    @pytest.mark.parametrize("body, code", [
        ("<GroundOverlay><Icon><href>a.png</href></Icon></GroundOverlay>",
         "kml.only-image-overlay"),
        ("<NetworkLink><Link><href>http://x/</href></Link></NetworkLink>",
         "kml.only-network-links"),
        (placemark("", "empty"), "kml.no-features"),
    ])
    def test_says_why_nothing_can_be_drawn(self, body, code):
        with pytest.raises(VectorRejected) as error:
            self.policy.validate(read(kml(body)))
        assert error.value.code == code

    def test_warnings(self):
        content = read(kml(
            "<NetworkLink><Link><href>http://x/</href></Link></NetworkLink>"
            + placemark(square(closed=False)) + placemark(point(2.35, 48.85))))
        codes = [w.code for w in self.policy.validate(content)]
        assert codes == ["kml.warning.ignored-network-links", "kml.warning.rings-closed"]
        far = read(kml(placemark(point(2.35, 48.85))))
        assert [w.code for w in self.policy.validate(far)] == ["kml.warning.outside-peru"]
