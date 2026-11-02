"""Spatial objects for the Spatial tools (Create Points, Distance, Spatial Info, Buffer,
Trade Area, Poly-Build/Split, Spatial Match, Find Nearest, Generalize, Smooth, Make Grid).

A SpatialObj travels through the engine as GeoJSON text in WGS84 lon/lat, the same text
Designer shows and the .yxdb reader produces. Distances are geodesic on the WGS84
ellipsoid (Vincenty); areas use the sphere of equal area. Planar work (buffers, grids,
generalising) happens in a local azimuthal-equidistant projection measured in miles,
centred on the object, then goes back to lon/lat.

Every function is registered on the DuckDB connection as ayx_st_* (register(c)).
"""
from __future__ import annotations

import functools
import json
import math

from shapely import geometry as sg
from shapely import ops as so

MILE_KM = 1.609344
UNIT_MI = {"miles": 1.0, "kilometers": 1 / MILE_KM, "meters": 1 / (MILE_KM * 1000),
           "feet": 1 / 5280.0, "mi": 1.0, "km": 1 / MILE_KM}
A_WGS, F_WGS = 6378137.0, 1 / 298.257223563
B_WGS = A_WGS * (1 - F_WGS)
R_AUTH_MI = 6371.0072 / MILE_KM   # radius of the sphere with the ellipsoid's area
R_MEAN_MI = 6371.0088 / MILE_KM


# ------------------------------------------------------------------ geojson ---

def _rings_to_polys(rings: list) -> list:
    """Designer writes a multi-part polygon as ONE ring list: rebuild outer/holes."""
    polys: list = []
    for r in rings:
        ring = sg.Polygon(r)
        host = next((p for p in polys if p[0].contains(ring.representative_point())), None)
        if host is None:
            polys.append([ring, []])
        else:
            host[1].append(r)
    return [sg.Polygon(p[0].exterior.coords, p[1]) for p in polys]


def load(text):
    """GeoJSON text (standard, or Designer's ring-list MultiPolygon) -> shapely geometry."""
    if text is None or text == "":
        return None
    g = json.loads(text) if isinstance(text, str) else text
    if g.get("type") == "MultiPolygon":
        c = g.get("coordinates") or []
        if c and c[0] and c[0][0] and isinstance(c[0][0][0], (int, float)):
            parts = _rings_to_polys(c)
            return parts[0] if len(parts) == 1 else sg.MultiPolygon(parts)
    return sg.shape(g)


def _cw(geom):
    """Designer stores polygon rings clockwise (holes counter-clockwise), keeping the start point."""
    from shapely.geometry.polygon import orient
    if geom.geom_type == "Polygon":
        return orient(geom, -1.0)
    if geom.geom_type == "MultiPolygon":
        return sg.MultiPolygon([orient(p, -1.0) for p in geom.geoms])
    return geom


def dump(geom) -> "str | None":
    if geom is None or geom.is_empty:
        return None
    return json.dumps(sg.mapping(_cw(geom)), separators=(",", ":"))


R_AYX_MI = 3956.5625  # Designer's sphere: DistanceMiles, buffers and grids all use it


def destination(lon, lat, bearing_deg, miles):
    """The point `miles` from (lon, lat) along a great circle on Designer's sphere."""
    p1, l1, b, d = math.radians(lat), math.radians(lon), math.radians(bearing_deg), miles / R_AYX_MI
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    return (math.degrees(l2) + 540) % 360 - 180, math.degrees(p2)


def circle(lon, lat, miles):
    """Designer's point buffer: 100 vertices, due east first, clockwise in 3.6 degree steps,
    offset in plain degrees (latitude by d/R, longitude by d/(R cos lat)) on its sphere —
    matches Designer's 10-mile circles to its printed 6 decimals."""
    k_lat = math.degrees(miles / R_AYX_MI)
    k_lon = k_lat / math.cos(math.radians(lat))
    ring = [(lon + k_lon * math.sin(math.radians(90 + 3.6 * k)), lat + k_lat * math.cos(math.radians(90 + 3.6 * k)))
            for k in range(100)]
    return sg.Polygon(ring + ring[:1])


def sphere_miles(lon1, lat1, lon2, lat2) -> float:
    """Designer's DistanceMiles: great circle on its 3956.5625-mile sphere."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    c = math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(math.radians(lon2 - lon1))
    return math.acos(max(-1.0, min(1.0, c))) * R_AYX_MI


def rhumb_bearing(lon1, lat1, lon2, lat2) -> float:
    """Designer's DirectionDegrees: rhumb-line bearing, longitude difference NOT wrapped."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dpsi = math.log(math.tan(math.pi / 4 + p2 / 2) / math.tan(math.pi / 4 + p1 / 2))
    return math.degrees(math.atan2(math.radians(lon2 - lon1), dpsi)) % 360


# ---------------------------------------------------------------- geodesics ---

def vincenty(lon1, lat1, lon2, lat2) -> tuple[float, float]:
    """Ellipsoidal distance (miles) and initial bearing (degrees) on WGS84."""
    if lon1 == lon2 and lat1 == lat2:
        return 0.0, 0.0
    L = math.radians(lon2 - lon1)
    U1 = math.atan((1 - F_WGS) * math.tan(math.radians(lat1)))
    U2 = math.atan((1 - F_WGS) * math.tan(math.radians(lat2)))
    sU1, cU1, sU2, cU2 = math.sin(U1), math.cos(U1), math.sin(U2), math.cos(U2)
    lam = L
    for _ in range(200):
        sl, cl = math.sin(lam), math.cos(lam)
        ss = math.hypot(cU2 * sl, cU1 * sU2 - sU1 * cU2 * cl)
        if ss == 0:
            return 0.0, 0.0
        cs = sU1 * sU2 + cU1 * cU2 * cl
        sig = math.atan2(ss, cs)
        sa = cU1 * cU2 * sl / ss
        c2a = 1 - sa * sa
        c2sm = cs - 2 * sU1 * sU2 / c2a if c2a else 0.0
        C = F_WGS / 16 * c2a * (4 + F_WGS * (4 - 3 * c2a))
        prev = lam
        lam = L + (1 - C) * F_WGS * sa * (sig + C * ss * (c2sm + C * cs * (-1 + 2 * c2sm * c2sm)))
        if abs(lam - prev) < 1e-12:
            break
    else:  # nearly antipodal: fall back to the sphere
        return haversine(lon1, lat1, lon2, lat2), bearing(lon1, lat1, lon2, lat2)
    u2 = c2a * (A_WGS ** 2 - B_WGS ** 2) / B_WGS ** 2
    A = 1 + u2 / 16384 * (4096 + u2 * (-768 + u2 * (320 - 175 * u2)))
    B = u2 / 1024 * (256 + u2 * (-128 + u2 * (74 - 47 * u2)))
    ds = B * ss * (c2sm + B / 4 * (cs * (-1 + 2 * c2sm ** 2) - B / 6 * c2sm * (-3 + 4 * ss ** 2) * (-3 + 4 * c2sm ** 2)))
    metres = B_WGS * A * (sig - ds)
    az = math.degrees(math.atan2(cU2 * math.sin(lam), cU1 * sU2 - sU1 * cU2 * math.cos(lam)))
    return metres / 1609.344, az % 360


def haversine(lon1, lat1, lon2, lat2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * R_MEAN_MI * math.asin(min(1.0, math.sqrt(h)))


def bearing(lon1, lat1, lon2, lat2) -> float:
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360


CARDINAL = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def cardinal(deg: float) -> str:
    return CARDINAL[int(((deg % 360) + 22.5) // 45) % 8]


# --------------------------------------------------------- local projection ---

class Local:
    """Azimuthal equidistant projection (sphere, miles) centred on (lon0, lat0)."""

    def __init__(self, lon0: float, lat0: float):
        self.l0, self.p0 = math.radians(lon0), math.radians(lat0)

    def fwd(self, lon, lat, *_):
        p, l = math.radians(lat), math.radians(lon)
        cc = math.sin(self.p0) * math.sin(p) + math.cos(self.p0) * math.cos(p) * math.cos(l - self.l0)
        c = math.acos(max(-1.0, min(1.0, cc)))
        k = c / math.sin(c) if c else 1.0
        x = R_AYX_MI * k * math.cos(p) * math.sin(l - self.l0)
        y = R_AYX_MI * k * (math.cos(self.p0) * math.sin(p) - math.sin(self.p0) * math.cos(p) * math.cos(l - self.l0))
        return x, y

    def inv(self, x, y, *_):
        rho = math.hypot(x, y)
        if rho == 0:
            return math.degrees(self.l0), math.degrees(self.p0)
        c = rho / R_AYX_MI
        p = math.asin(math.cos(c) * math.sin(self.p0) + y * math.sin(c) * math.cos(self.p0) / rho)
        l = self.l0 + math.atan2(x * math.sin(c), rho * math.cos(self.p0) * math.cos(c) - y * math.sin(self.p0) * math.sin(c))
        return (math.degrees(l) + 540) % 360 - 180, math.degrees(p)

    def to_plane(self, g):
        return so.transform(self.fwd, g)

    def to_globe(self, g):
        return so.transform(self.inv, g)


def local_for(g) -> Local:
    c = g.centroid if not g.is_empty else sg.Point(0, 0)
    return Local(c.x, c.y)


# ---------------------------------------------------------------- measures ---

E2_WGS = F_WGS * (2 - F_WGS)
E_WGS = math.sqrt(E2_WGS)
# Designer's areas are WGS84 ellipsoid areas of polygons whose edges are straight in lon/lat,
# times this factor (measured: both truth polygons, at 18.5 and 40 degrees, agree to 3e-9).
# ponytail: the factor's origin is unknown — re-derive if a truth case disagrees.
AREA_SCALE = (1 - 2.528025119752364e-05) * (1 + 6.39e-10)
_GAUSS = [(-0.9739065285171717, 0.0666713443086881), (-0.8650633666889845, 0.1494513491505806),
          (-0.6794095682990244, 0.2190863625159820), (-0.4333953941292472, 0.2692667193099963),
          (-0.1488743389816312, 0.2955242247147529), (0.1488743389816312, 0.2955242247147529),
          (0.4333953941292472, 0.2692667193099963), (0.6794095682990244, 0.2190863625159820),
          (0.8650633666889845, 0.1494513491505806), (0.9739065285171717, 0.0666713443086881)]


def _q(lat_rad: float) -> float:
    """Ellipsoid area between the equator and a latitude, per radian of longitude, / (a^2/2)."""
    s = math.sin(lat_rad)
    return (1 - E2_WGS) * (s / (1 - E2_WGS * s * s) - math.log((1 - E_WGS * s) / (1 + E_WGS * s)) / (2 * E_WGS))


def _ring_area(coords) -> float:
    """Signed ellipsoid area (square miles) of a lon/lat ring with straight lon/lat edges."""
    tot = 0.0
    pts = list(coords)
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        if x1 == x2:
            continue
        mean_q = sum(w * _q(math.radians(y1 + (y2 - y1) * (t + 1) / 2)) for t, w in _GAUSS) / 2
        tot += math.radians(x2 - x1) * mean_q
    return tot * (A_WGS / 1609.344) ** 2 / 2 * AREA_SCALE


def area_mi(g) -> float:
    if g is None:
        return None
    polys = [g] if g.geom_type == "Polygon" else list(getattr(g, "geoms", [])) if g.geom_type == "MultiPolygon" else []
    return sum(abs(_ring_area(p.exterior.coords[:-1])) - sum(abs(_ring_area(h.coords[:-1])) for h in p.interiors)
               for p in polys)


def _lines(g) -> list:
    if g.geom_type in ("LineString", "LinearRing"):
        return [list(g.coords)]
    if g.geom_type == "Polygon":
        return [list(g.exterior.coords)] + [list(h.coords) for h in g.interiors]
    if hasattr(g, "geoms"):
        return [c for p in g.geoms for c in _lines(p)]
    return []


def length_mi(g) -> float:
    if g is None:
        return None
    # ponytail: measured — Designer's LengthMi is its 3956.5625-mile great circle times
    # (1 + 2.13e-8) on both truth polygons; the constant behind it is not known.
    k = 1 + 2.13e-8
    return k * sum(sphere_miles(*a, *b) for line in _lines(g) for a, b in zip(line, line[1:]))


def parts(g) -> int:
    if g is None:
        return None
    if g.geom_type == "Polygon":
        return 1 + len(g.interiors)
    if g.geom_type == "MultiPolygon":
        return sum(1 + len(p.interiors) for p in g.geoms)
    return len(g.geoms) if hasattr(g, "geoms") else 1


def points(g) -> int:
    if g is None:
        return None
    if g.geom_type == "Point":
        return 1
    if hasattr(g, "geoms") and g.geom_type == "MultiPoint":
        return len(g.geoms)
    ring = g.geom_type.endswith("Polygon")  # a ring's closing point is not counted
    return sum(len(line) - ring for line in _lines(g))


OBJ_TYPE = {"Point": "Point", "MultiPoint": "MultiPoint", "LineString": "Line", "MultiLineString": "Line",
            "Polygon": "Polygon", "MultiPolygon": "Polygon"}


def centroid(g):
    if g is None:
        return None
    return g.centroid if g.geom_type not in ("Point",) else g


def distance_mi(src, dst, inside_edge: bool = False) -> "tuple[float, float] | None":
    """(miles, bearing) from a point (or a centroid) to the nearest part of dst.
    A point inside a polygon is 0 away, or -(distance to the edge) when inside_edge."""
    if src is None or dst is None:
        return None
    p = src if src.geom_type == "Point" else src.centroid
    if dst.geom_type == "Point":
        return sphere_miles(p.x, p.y, dst.x, dst.y), rhumb_bearing(p.x, p.y, dst.x, dst.y)
    loc = Local(p.x, p.y)
    plane = loc.to_plane(dst)
    origin = sg.Point(0, 0)
    near = so.nearest_points(origin, plane.boundary if inside_edge and plane.contains(origin) else plane)[1]
    lon, lat = loc.inv(near.x, near.y)
    d, az = sphere_miles(p.x, p.y, lon, lat), rhumb_bearing(p.x, p.y, lon, lat)
    if plane.geom_type.endswith("Polygon") and plane.contains(origin):
        return (-d if inside_edge else 0.0), az
    return d, az


def buffer_mi(g, miles: float, resolution: int = 16):
    if g is None:
        return None
    if g.geom_type == "Point":
        return circle(g.x, g.y, miles)
    if g.geom_type == "Polygon" and miles > 0 and not g.interiors:
        out = _buffer_ring(list(_cw(g).exterior.coords)[:-1], miles)
        if out is not None:
            return out
    # ponytail: lines / polygons are buffered in a local plane; Designer's corner
    # rounding for these is not pinned down yet (point buffers are exact).
    loc = local_for(g)
    return loc.to_globe(loc.to_plane(g).buffer(miles, quad_segs=resolution))


def _buffer_ring(ring: list, miles: float):
    """Designer's polygon buffer (matched on a truth triangle): walk the clockwise ring; at
    each corner sweep an arc from the incoming edge's outward normal to the outgoing one in
    floor(sweep / 15) equal steps; straight offset edges join the arcs. Edge directions
    are taken in raw lon/lat degrees, offsets on Designer's sphere at the corner's latitude.
    Returns None for a ring with a concave corner (handled by the general buffer)."""
    n = len(ring)
    if n < 3:
        return None
    k_lat = math.degrees(miles / R_AYX_MI)

    def normal(p, q):  # outward normal (compass degrees) of edge p->q on a clockwise ring
        return (math.degrees(math.atan2(q[0] - p[0], q[1] - p[1])) - 90) % 360
    pts = []
    for i in range(n):
        prev, v, nxt = ring[i - 1], ring[i], ring[(i + 1) % n]
        a_in, a_out = normal(prev, v), normal(v, nxt)
        sweep = (a_out - a_in) % 360
        if sweep > 180:
            return None  # ponytail: concave corner — Designer's handling not pinned down yet
        steps = max(1, math.floor(sweep / 15 + 1e-9))  # fits 90->6, 112.6->7, 117.6->7, 129.8->8
        k_lon = k_lat / math.cos(math.radians(v[1]))
        for k in range(steps + 1):
            t = math.radians(a_in + sweep * k / steps)
            pts.append((v[0] + k_lon * math.sin(t), v[1] + k_lat * math.cos(t)))
    return sg.Polygon(pts + pts[:1])


def _douglas_peucker(pts: list, eps: float) -> list:
    """Indexes kept by Douglas-Peucker over an open point list (a ring keeps its closing point)."""
    keep = {0, len(pts) - 1}
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = pts[i], pts[j]
        dx, dy = x2 - x1, y2 - y1
        span = math.hypot(dx, dy)
        best, far = -1.0, None
        for k in range(i + 1, j):
            px, py = pts[k][0] - x1, pts[k][1] - y1
            # ponytail: on exact ties (a circle) Designer's choice follows its float noise; this
            # form matches its 3-mile truth circle, the 1-mile one differs by one tied vertex.
            d = abs(dx * py - dy * px) / span if span else math.hypot(px, py)
            if d > best:
                best, far = d, k
        if far is not None and best > eps:
            keep.add(far)
            stack += [(i, far), (far, j)]
    return sorted(keep)


def generalize_mi(g, miles: float):
    """Designer's Generalize: Douglas-Peucker in raw lon/lat degrees, the threshold turned
    into degrees on its sphere (matched the vertices kept on two truth circles)."""
    if g is None or g.geom_type == "Point":
        return g
    eps = math.degrees(miles / R_AYX_MI)

    def line(coords):
        c = list(coords)
        return [c[k] for k in _douglas_peucker(c, eps)]

    def one(p):
        if p.geom_type == "Polygon":
            return sg.Polygon(line(_cw(p).exterior.coords), [line(h.coords) for h in _cw(p).interiors])
        if p.geom_type == "LineString":
            return sg.LineString(line(p.coords))
        return p
    return type(g)([one(p) for p in g.geoms]) if hasattr(g, "geoms") else one(g)


def smooth_mi(g, passes: int, max_radius_mi: float):
    """Chaikin corner cutting, each cut no further than max_radius from the original corner."""
    if g is None or g.geom_type == "Point":
        return g
    loc = local_for(g)
    plane = loc.to_plane(g)

    def cut(coords, closed):
        pts = list(coords[:-1] if closed else coords)
        for _ in range(max(1, int(passes))):
            out = [] if closed else [pts[0]]
            n = len(pts)
            for i in range(n if closed else n - 1):
                (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
                seg = math.hypot(x1 - x0, y1 - y0)
                t = min(0.25, max_radius_mi / seg) if seg else 0.25
                out += [(x0 + t * (x1 - x0), y0 + t * (y1 - y0)), (x1 - t * (x1 - x0), y1 - t * (y1 - y0))]
            if not closed:
                out.append(pts[-1])
            pts = out
        return pts + [pts[0]] if closed else pts

    def one(p):
        if p.geom_type == "Polygon":
            return sg.Polygon(cut(p.exterior.coords, True), [cut(h.coords, True) for h in p.interiors])
        if p.geom_type == "LineString":
            return sg.LineString(cut(p.coords, False))
        return p
    smoothed = type(plane)([one(p) for p in plane.geoms]) if hasattr(plane, "geoms") else one(plane)
    return loc.to_globe(smoothed)


def grid(g, size_mi: float, clip: bool = False) -> list:
    """Designer's Make Grid: cells Grid{col}_{row} from the extent's top-left corner, size_mi
    tall on its sphere; each row's width is measured on that row's edge nearer the equator."""
    if g is None:
        return []
    x0, y0, x1, y1 = g.bounds
    per_deg = R_AYX_MI * math.pi / 180
    dlat = size_mi / per_deg
    out, r = [], 0
    while y1 - r * dlat > y0 or r == 0:
        top, bottom = y1 - r * dlat, y1 - (r + 1) * dlat
        ref = 0.0 if top * bottom < 0 else min(abs(top), abs(bottom))
        dlon = size_mi / (per_deg * math.cos(math.radians(ref)))
        c = 0
        while x0 + c * dlon < x1 or c == 0:
            left, right = x0 + c * dlon, x0 + (c + 1) * dlon
            cell = sg.Polygon([(left, top), (right, top), (right, bottom), (left, bottom), (left, top)])
            if clip:
                cell = cell.intersection(g)
            if not cell.is_empty:
                out.append((f"Grid{c}_{r}", cell))
            c += 1
        r += 1
    return out


MATCH = {
    "intersects": lambda t, u: t.intersects(u),
    "contains": lambda t, u: t.contains(u),
    "within": lambda t, u: t.within(u),
    "touches": lambda t, u: t.touches(u),
    "touchesorintersects": lambda t, u: t.intersects(u),
    "boundingrectangleonly": lambda t, u: sg.box(*t.bounds).intersects(sg.box(*u.bounds)),
}


def build(pts: list, how: str):
    """Poly-Build: points in sequence -> polygon / polyline, or their convex hull."""
    xy = [(p.x, p.y) for p in (load(t) for t in pts or []) if p is not None]
    if not xy:
        return None
    how = (how or "SequencePolygon").lower()
    if how == "convexhull":
        return sg.MultiPoint(xy).convex_hull
    if how == "sequencepolyline":
        return sg.LineString(xy) if len(xy) > 1 else sg.Point(xy[0])
    if len(xy) < 3:
        return sg.LineString(xy) if len(xy) > 1 else sg.Point(xy[0])
    return sg.Polygon(xy)


# ---------------------------------------------------------------- DuckDB UDFs ---

def _safe(fn):
    @functools.wraps(fn)  # DuckDB reads the argument count from the signature
    def wrap(*a):
        try:
            return fn(*a)
        except Exception:  # noqa: BLE001 - a bad object yields Null, as Designer's conversion errors do
            return None
    return wrap


def _units(u):
    return UNIT_MI.get(str(u or "miles").lower(), 1.0)


def _ends(g):
    """Start / end vertex as Designer reports them: rings in stored (clockwise) order, and a
    ring's end is its last vertex before the closing point."""
    if g.geom_type == "Point":
        return (g.x, g.y), (g.x, g.y)
    lines = _lines(_cw(g))
    if not lines:
        return (None, None), (None, None)
    last = lines[-1]
    return lines[0][0], (last[-2] if g.geom_type.endswith("Polygon") and len(last) > 1 else last[-1])


def _info(text, item):
    g = load(text)
    if g is None:
        return None
    it = str(item)
    if it == "AreaSqMi":
        return area_mi(g)
    if it == "AreaSqKm":
        return area_mi(g) * MILE_KM ** 2
    if it == "LengthMi":
        return length_mi(g)
    if it == "LengthKm":
        return length_mi(g) * MILE_KM
    if it == "NumParts":
        return parts(g)
    if it == "NumPoints":
        return points(g)
    c = centroid(g)
    x0, y0, x1, y1 = g.bounds
    start, end = _ends(g)
    return {"CentroidX": c.x, "CentroidY": c.y, "BR_Left": x0, "BR_Right": x1, "BR_Top": y1, "BR_Bottom": y0,
            "Start_X": start[0], "Start_Y": start[1], "End_X": end[0], "End_Y": end[1]}.get(it)


def _info_obj(text, item):
    g = load(text)
    if g is None:
        return None
    x0, y0, x1, y1 = g.bounds
    line = _lines(g)
    if (x0, y0) == (x1, y1):
        rect = sg.Point(x0, y0)  # a point's rectangle is the point itself
    elif x0 == x1 or y0 == y1:
        rect = sg.LineString([(x0, y1), (x1, y0)])
    else:  # from the top-left corner, clockwise — as Designer writes it
        rect = sg.Polygon([(x0, y1), (x1, y1), (x1, y0), (x0, y0), (x0, y1)])
    return dump({"Centroid": centroid(g), "BR_Polygon": rect,
                 "BR_TopLeft": sg.Point(x0, y1), "BR_BottomRight": sg.Point(x1, y0),
                 "Start": sg.Point(_ends(g)[0]), "End": sg.Point(_ends(g)[1])}.get(item))


def _info_type(text):
    g = load(text)
    return None if g is None else OBJ_TYPE.get(g.geom_type, g.geom_type)


def _distance(src, dst, units, inside_edge):
    r = distance_mi(load(src), load(dst), bool(inside_edge))
    return None if r is None else r[0] / _units(units)


def _direction(src, dst, as_text):
    r = distance_mi(load(src), load(dst))
    if r is None:
        return None
    return cardinal(r[1]) if as_text else None


def _degrees(src, dst):
    r = distance_mi(load(src), load(dst))
    return None if r is None else r[1]


def _match(t, u, method):
    a, b = load(t), load(u)
    if a is None or b is None:
        return None
    return bool(MATCH.get(str(method or "intersects").lower(), MATCH["intersects"])(a, b))


def _poly_split(text, how):
    """List of [part geojson, sequence number, is hole] for Poly-Split."""
    g = load(text)
    if g is None:
        return []
    how = str(how or "Point").lower()
    if how == "point":  # every vertex in stored (clockwise) order, closing point included, from 0
        pts = [c for line in _lines(_cw(g)) for c in line] if g.geom_type != "Point" else [(g.x, g.y)]
        return [{"g": dump(sg.Point(p)), "n": k, "h": None} for k, p in enumerate(pts)]
    polys = [g] if g.geom_type == "Polygon" else list(g.geoms) if hasattr(g, "geoms") else [g]
    out = []
    for p in polys:
        if how == "regionswithholes" or p.geom_type != "Polygon":
            out.append({"g": dump(p), "n": len(out) + 1, "h": False})
        else:
            out.append({"g": dump(sg.Polygon(p.exterior.coords)), "n": len(out) + 1, "h": False})
            out += [{"g": dump(sg.Polygon(h.coords)), "n": len(out) + 1 + k, "h": True} for k, h in enumerate(p.interiors)]
    return out


PROCESS = {
    "combine": lambda a, b: a.union(b),
    "intersection": lambda a, b: a.intersection(b),
    "inverseintersection": lambda a, b: a.symmetric_difference(b),
    "cut1_from2": lambda a, b: b.difference(a),
    "cut2_from1": lambda a, b: a.difference(b),
}


def _process(g1, g2, action):
    """Spatial Process: a third object from the record's two objects (lon/lat plane, as stored)."""
    a, b = load(g1), load(g2)
    if a is None or b is None:
        return dump(a or b) if str(action).lower() == "combine" else None
    fn = PROCESS.get(str(action or "").lower())
    if fn is None:
        raise ValueError(f'An unknown action was specified: "{action}"')
    return dump(fn(a, b))


def _grid(text, size, units, clip):
    return [{"name": n, "g": dump(c), "k": k} for k, (n, c) in enumerate(grid(load(text), float(size) * _units(units), bool(clip)))]


V, D, B = "VARCHAR", "DOUBLE", "BOOLEAN"
UDFS = [
    ("ayx_st_point", _safe(lambda x, y: dump(sg.Point(float(x), float(y))) if x is not None and y is not None else None), [D, D], V),
    ("ayx_st_info", _safe(_info), [V, V], D),
    ("ayx_st_info_obj", _safe(_info_obj), [V, V], V),
    ("ayx_st_type", _safe(_info_type), [V], V),
    ("ayx_st_distance", _safe(_distance), [V, V, V, B], D),
    ("ayx_st_cardinal", _safe(lambda s, d: _direction(s, d, True)), [V, V], V),
    ("ayx_st_degrees", _safe(_degrees), [V, V], D),
    ("ayx_st_buffer", _safe(lambda g, d, u: dump(buffer_mi(load(g), float(d) * _units(u)))), [V, D, V], V),
    ("ayx_st_generalize", _safe(lambda g, d, u: dump(generalize_mi(load(g), float(d) * _units(u)))), [V, D, V], V),
    ("ayx_st_smooth", _safe(lambda g, n, r, u: dump(smooth_mi(load(g), int(n), float(r) * _units(u)))), [V, D, D, V], V),
    ("ayx_st_match", _safe(_match), [V, V, V], B),
    ("ayx_st_build", _safe(lambda pts, how: dump(build(pts, how))), ["VARCHAR[]", V], V),
    ("ayx_st_split", _safe(_poly_split), [V, V], "STRUCT(g VARCHAR, n INTEGER, h BOOLEAN)[]"),
    ("ayx_st_grid", _safe(_grid), [V, D, V, B], "STRUCT(name VARCHAR, g VARCHAR, k INTEGER)[]"),
    ("ayx_st_process", _safe(_process), [V, V, V], V),
    ("ayx_st_union", _safe(lambda gs: dump(so.unary_union([load(x) for x in gs or [] if x]))), ["VARCHAR[]"], V),
]


def register(c) -> None:
    for name, fn, args, ret in UDFS:
        try:
            c.create_function(name, fn, args, ret, null_handling="special")
        except Exception:  # noqa: BLE001 - already registered on this connection
            pass


if __name__ == "__main__":
    # self-check: Boulder -> Denver is ~24.6 geodesic miles; a 1-mile point buffer covers ~3.14 sq mi
    d, az = vincenty(-105.27, 40.015, -104.99, 39.74)
    assert 24 < d < 25.5 and 130 < az < 145, (d, az)
    b = buffer_mi(sg.Point(-105.27, 40.015), 1.0)
    assert abs(area_mi(b) - math.pi) < 0.02, area_mi(b)
    sq = build([dump(sg.Point(*p)) for p in [(0, 0), (1, 0), (1, 1), (0, 1)]], "SequencePolygon")
    assert sq.geom_type == "Polygon" and abs(area_mi(sq) - 4776) < 30, area_mi(sq)  # 1x1 degree at the equator
    assert cardinal(az) == "SE"
    print("spatial self-check ok", round(d, 4), round(az, 2), round(area_mi(b), 4))
