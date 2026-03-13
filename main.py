#!/usr/bin/env python3
"""
pirate_map_vector.py — Generate a vector pirate-themed PDF map from OSM data.

Uses the Overpass API to fetch real vector geometry (roads, water, buildings,
parks, coastline) and draws everything as native PDF vector paths via reportlab.
The result stays crisp at any zoom level.

Configure the map by editing the constants at the top of the file.
"""

import math
import os
import time
from dataclasses import dataclass, field

import requests
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.lib.colors import Color
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont


# ---------------------------------------------------------------------------
# Configuration & color palette
# ---------------------------------------------------------------------------

# Pirate parchment palette (R, G, B each 0–1)
PARCHMENT_BG    = Color(0.92, 0.87, 0.76)    # page background
WATER_FILL      = Color(0.84, 0.80, 0.72)    # light parchment for water
WATER_STROKE    = Color(0.65, 0.58, 0.48)
PARK_FILL       = Color(0.78, 0.80, 0.65, alpha=0.5)
BUILDING_FILL   = Color(0.75, 0.68, 0.58)
BUILDING_STROKE = Color(0.55, 0.48, 0.38)
ROAD_MAJOR      = Color(0.40, 0.30, 0.18)    # dark brown ink
ROAD_MINOR      = Color(0.55, 0.45, 0.32)
ROAD_PATH       = Color(0.65, 0.58, 0.48)
RAILWAY_COLOR   = Color(0.35, 0.28, 0.20)
BORDER_COLOR    = Color(0.30, 0.22, 0.12)
TEXT_COLOR       = Color(0.30, 0.22, 0.12)
COASTLINE_COLOR = Color(0.40, 0.35, 0.25)
LABEL_COLOR     = Color(0.35, 0.25, 0.15)

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "PirateMapVectorGen/1.0 (personal use)"

# Map settings
CENTER_LAT = 55.69619
CENTER_LON = 12.54896
ZOOM = 14
TITLE = "Nørrebro/Nordvest"
OUTPUT_FILE = "pirate_map.pdf"
ORIENTATION = "landscape"


# ---------------------------------------------------------------------------
# Geo / projection helpers
# ---------------------------------------------------------------------------
1
def mercator_project(lat: float, lon: float) -> tuple[float, float]:
    """Project lat/lon to Web Mercator x, y (meters)."""
    x = lon * 20037508.34 / 180.0
    y_rad = math.radians(lat)
    y = math.log(math.tan(math.pi / 4 + y_rad / 2))
    y = y * 20037508.34 / math.pi
    return x, y


def compute_bbox_from_center(lat: float, lon: float, zoom: float) -> tuple:
    """
    Compute a bounding box (south, west, north, east) centered on lat/lon
    that fits an A4 landscape page at the given conceptual zoom.
    Zoom is approximate: higher = smaller area = more detail.
    """
    # Approximate meters-per-degree at this latitude
    m_per_deg_lat = 111320.0
    m_per_deg_lon = 111320.0 * math.cos(math.radians(lat))

    # Target area width in meters — exponential scale similar to OSM zoom
    # zoom 14 ≈ 3km across, zoom 16 ≈ 750m across
    width_m = 80000 / (2 ** (zoom - 10))

    # A4 landscape aspect ratio
    aspect = 297.0 / 210.0
    height_m = width_m / aspect

    dlat = (height_m / 2) / m_per_deg_lat
    dlon = (width_m / 2) / m_per_deg_lon

    return (lat - dlat, lon - dlon, lat + dlat, lon + dlon)


# ---------------------------------------------------------------------------
# Overpass API queries
# ---------------------------------------------------------------------------

def overpass_query(query: str) -> dict:
    """Run an Overpass QL query and return the JSON result."""
    resp = requests.post(
        OVERPASS_URL,
        data={"data": query},
        headers={"User-Agent": USER_AGENT},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()


def fetch_osm_data(bbox: tuple) -> dict:
    """
    Fetch vector features from OSM via Overpass for the given bbox.
    Returns a dict with categorized features.
    """
    s, w, n, e = bbox
    bb = f"{s},{w},{n},{e}"

    # Single compound query to minimize API calls
    query = f"""
    [out:json][timeout:90];
    (
      // Water bodies
      way["natural"="water"]({bb});
      relation["natural"="water"]({bb});
      way["natural"="coastline"]({bb});
      way["waterway"~"river|canal|stream"]({bb});

      // Parks / green
      way["leisure"="park"]({bb});
      way["landuse"~"grass|forest|meadow"]({bb});

      // Buildings
      way["building"]({bb});

      // Roads by class
      way["highway"~"motorway|trunk|primary|secondary"]({bb});
      way["highway"~"tertiary|residential|unclassified|living_street"]({bb});
      way["highway"~"pedestrian|footway|cycleway|path|service"]({bb});

      // Railway
      way["railway"="rail"]({bb});
    );
    out body;
    >;
    out skel qt;
    """

    print("Querying Overpass API (this may take 10–30s) …")
    t0 = time.time()
    data = overpass_query(query)
    print(f"  Received {len(data.get('elements', []))} elements in {time.time()-t0:.1f}s")
    return data


# ---------------------------------------------------------------------------
# Parse OSM elements into drawable features
# ---------------------------------------------------------------------------

@dataclass
class Feature:
    category: str          # e.g. "water", "road_major", "building"
    coords: list           # list of (lat, lon) tuples
    is_closed: bool = False
    name: str = ""
    tags: dict = field(default_factory=dict)


def parse_features(data: dict) -> list[Feature]:
    """Parse Overpass JSON into a list of Feature objects."""
    # Build node lookup
    nodes = {}
    for el in data.get("elements", []):
        if el["type"] == "node":
            nodes[el["id"]] = (el["lat"], el["lon"])

    # Build lookup of way IDs that belong to water/park relations
    # so we can categorize tagless member ways correctly
    relation_way_categories = {}
    for el in data.get("elements", []):
        if el["type"] != "relation":
            continue
        tags = el.get("tags", {})
        cat = None
        if tags.get("natural") == "water":
            cat = "water"
        elif tags.get("leisure") == "park" or tags.get("landuse") in (
            "grass", "forest", "meadow"
        ):
            cat = "park"
        if cat:
            for member in el.get("members", []):
                if member["type"] == "way":
                    relation_way_categories[member["ref"]] = cat

    features = []

    for el in data.get("elements", []):
        if el["type"] != "way":
            continue
        tags = el.get("tags", {})
        node_ids = el.get("nodes", [])
        coords = [nodes[nid] for nid in node_ids if nid in nodes]
        if len(coords) < 2:
            continue

        is_closed = len(node_ids) > 2 and node_ids[0] == node_ids[-1]
        name = tags.get("name", "")

        # Categorize
        cat = None
        if tags.get("natural") == "water" or tags.get("natural") == "coastline":
            cat = "water"
        elif tags.get("waterway") in ("river", "canal", "stream"):
            cat = "waterway"
        elif tags.get("leisure") == "park" or tags.get("landuse") in (
            "grass", "forest", "meadow"
        ):
            cat = "park"
        elif "building" in tags:
            cat = "building"
        elif tags.get("highway") in ("motorway", "trunk", "primary", "secondary"):
            cat = "road_major"
        elif tags.get("highway") in (
            "tertiary", "residential", "unclassified", "living_street"
        ):
            cat = "road_minor"
        elif tags.get("highway") in (
            "pedestrian", "footway", "cycleway", "path", "service"
        ):
            cat = "road_path"
        elif tags.get("railway") == "rail":
            cat = "railway"

        # Fall back to category inherited from parent relation
        if cat is None:
            cat = relation_way_categories.get(el["id"])

        if cat:
            features.append(Feature(
                category=cat, coords=coords, is_closed=is_closed,
                name=name, tags=tags
            ))

    print(f"  Parsed {len(features)} drawable features")
    return features


# ---------------------------------------------------------------------------
# Coordinate transform: geo → page points
# ---------------------------------------------------------------------------

class GeoTransform:
    """Transforms (lat, lon) → (page_x, page_y) in PDF points."""

    def __init__(self, bbox: tuple, page_rect: tuple):
        """
        bbox: (south, west, north, east)
        page_rect: (x_min, y_min, x_max, y_max) in PDF points
        """
        s, w, n, e = bbox
        self.mx_min, self.my_min = mercator_project(s, w)
        self.mx_max, self.my_max = mercator_project(n, e)

        self.px_min, self.py_min, self.px_max, self.py_max = page_rect

    def __call__(self, lat: float, lon: float) -> tuple[float, float]:
        mx, my = mercator_project(lat, lon)
        # Normalize to 0–1
        nx = (mx - self.mx_min) / (self.mx_max - self.mx_min)
        ny = (my - self.my_min) / (self.my_max - self.my_min)
        # Map to page coords
        px = self.px_min + nx * (self.px_max - self.px_min)
        py = self.py_min + ny * (self.py_max - self.py_min)
        return px, py


# ---------------------------------------------------------------------------
# Drawing functions (vector, directly on reportlab canvas)
# ---------------------------------------------------------------------------

def draw_features(c: canvas.Canvas, features: list[Feature], xf: GeoTransform):
    """Draw all features as vector paths on the canvas."""

    # Draw order: water → parks → buildings → paths → roads → railway
    draw_order = [
        "water", "waterway", "park", "building",
        "road_path", "road_minor", "road_major", "railway",
    ]

    # Group features by category
    by_cat = {}
    for f in features:
        by_cat.setdefault(f.category, []).append(f)

    for cat in draw_order:
        cat_features = by_cat.get(cat, [])
        if not cat_features:
            continue

        for feat in cat_features:
            pts = [xf(lat, lon) for lat, lon in feat.coords]
            if len(pts) < 2:
                continue

            p = c.beginPath()
            p.moveTo(*pts[0])
            for pt in pts[1:]:
                p.lineTo(*pt)

            if cat == "water":
                if feat.is_closed:
                    p.close()
                    c.setFillColor(WATER_FILL)
                    c.setStrokeColor(WATER_STROKE)
                    c.setLineWidth(0.3)
                    c.drawPath(p, fill=1, stroke=1)
                else:
                    c.setStrokeColor(WATER_STROKE)
                    c.setLineWidth(0.5)
                    c.drawPath(p, fill=0, stroke=1)

            elif cat == "waterway":
                c.setStrokeColor(WATER_STROKE)
                c.setLineWidth(1.0)
                c.setLineCap(1)  # round cap
                c.drawPath(p, fill=0, stroke=1)

            elif cat == "park":
                if feat.is_closed:
                    p.close()
                    c.setFillColor(PARK_FILL)
                    c.setStrokeColor(PARK_FILL)
                    c.setLineWidth(0)
                    c.drawPath(p, fill=1, stroke=0)

            elif cat == "building":
                if feat.is_closed:
                    p.close()
                    c.setFillColor(BUILDING_FILL)
                    c.setStrokeColor(BUILDING_STROKE)
                    c.setLineWidth(0.15)
                    c.drawPath(p, fill=1, stroke=1)

            elif cat == "road_major":
                c.setStrokeColor(ROAD_MAJOR)
                c.setLineWidth(1.8)
                c.setLineCap(1)
                c.setLineJoin(1)
                c.drawPath(p, fill=0, stroke=1)

            elif cat == "road_minor":
                c.setStrokeColor(ROAD_MINOR)
                c.setLineWidth(0.9)
                c.setLineCap(1)
                c.setLineJoin(1)
                c.drawPath(p, fill=0, stroke=1)

            elif cat == "road_path":
                c.setStrokeColor(ROAD_PATH)
                c.setLineWidth(0.4)
                c.setDash(2, 2)
                c.setLineCap(1)
                c.drawPath(p, fill=0, stroke=1)
                c.setDash()  # reset

            elif cat == "railway":
                # Dashed line for rail
                c.setStrokeColor(RAILWAY_COLOR)
                c.setLineWidth(0.7)
                c.setDash(4, 3)
                c.drawPath(p, fill=0, stroke=1)
                c.setDash()


def draw_water_hatch_lines(c: canvas.Canvas, page_rect: tuple):
    """Draw subtle horizontal wave lines across water areas for a hand-drawn feel."""
    # This is a subtle background effect on the full map — gives the parchment
    # a faint wave texture in empty (non-land) areas.
    # We skip this to keep it clean, but the function is here if desired.
    pass


def draw_compass_rose(c: canvas.Canvas, cx: float, cy: float, size: float):
    """Draw a vector compass rose."""
    c.saveState()
    c.setStrokeColor(BORDER_COLOR)
    c.setLineWidth(1.0)

    dark_fill = BORDER_COLOR
    light_fill = Color(0.75, 0.68, 0.55)

    # Four main points
    for angle, filled in [(90, True), (0, True), (270, True), (180, True)]:
        c.saveState()
        c.translate(cx, cy)
        c.rotate(angle)
        # Draw a narrow triangle pointing up
        p = c.beginPath()
        p.moveTo(0, size)           # tip
        p.lineTo(-size * 0.12, 0)   # base left
        p.lineTo(size * 0.12, 0)    # base right
        p.close()
        c.setFillColor(dark_fill if angle in (90, 0) else light_fill)
        c.drawPath(p, fill=1, stroke=1)
        c.restoreState()

    # Diagonal points (smaller)
    for angle in [45, 135, 225, 315]:
        c.saveState()
        c.translate(cx, cy)
        c.rotate(angle)
        s2 = size * 0.6
        p = c.beginPath()
        p.moveTo(0, s2)
        p.lineTo(-s2 * 0.1, 0)
        p.lineTo(s2 * 0.1, 0)
        p.close()
        c.setFillColor(light_fill)
        c.setStrokeColor(BORDER_COLOR)
        c.setLineWidth(0.5)
        c.drawPath(p, fill=1, stroke=1)
        c.restoreState()

    # Center circle
    c.setFillColor(light_fill)
    c.setStrokeColor(BORDER_COLOR)
    c.setLineWidth(1)
    r = size * 0.15
    c.circle(cx, cy, r, fill=1, stroke=1)

    # Cardinal labels
    font_size = size * 0.3
    c.setFillColor(TEXT_COLOR)
    c.setFont("Serif-Bold", font_size)
    offset = size + font_size * 0.8
    c.drawCentredString(cx, cy + offset, "N")
    c.drawCentredString(cx, cy - offset - font_size * 0.3, "S")
    c.drawCentredString(cx + offset + font_size * 0.2, cy - font_size * 0.15, "E")
    c.drawCentredString(cx - offset - font_size * 0.2, cy - font_size * 0.15, "W")

    c.restoreState()


def draw_ornate_border(c: canvas.Canvas, w: float, h: float, margin: float):
    """Draw a double-line ornate border with corner decorations."""
    c.saveState()
    c.setStrokeColor(BORDER_COLOR)

    # Outer border
    c.setLineWidth(2.0)
    c.rect(margin, margin, w - 2 * margin, h - 2 * margin, fill=0, stroke=1)

    # Inner border
    inset = margin + 4
    c.setLineWidth(0.8)
    c.rect(inset, inset, w - 2 * inset, h - 2 * inset, fill=0, stroke=1)

    # Corner flourishes — small circles at inner border corners
    r = 4
    for x in [inset, w - inset]:
        for y in [inset, h - inset]:
            c.circle(x, y, r, fill=0, stroke=1)

    c.restoreState()


def draw_legend_box(c: canvas.Canvas, w: float, h: float, title: str, margin: float):
    """Draw a small legend box in the bottom right."""
    c.saveState()

    font_size_title = 12

    c.setFont("Serif-Bold", font_size_title)
    tw = c.stringWidth(title, "Serif-Bold", font_size_title)

    padding = 8
    box_w = tw + 2 * padding
    box_h = font_size_title + 2 * padding
    bx = w - margin - box_w - 6
    by = margin + 6

    # Background
    c.setFillColor(Color(0.92, 0.87, 0.76, alpha=0.9))
    c.setStrokeColor(BORDER_COLOR)
    c.setLineWidth(0.8)
    c.roundRect(bx, by, box_w, box_h, 4, fill=1, stroke=1)

    # Title
    c.setFillColor(TEXT_COLOR)
    c.setFont("Serif-Bold", font_size_title)
    c.drawCentredString(bx + box_w / 2, by + padding, title)

    c.restoreState()


def draw_attribution(c: canvas.Canvas, w: float, margin: float):
    """OSM attribution — required by usage policy."""
    c.saveState()
    c.setFont("Serif", 6)
    c.setFillColor(Color(0.50, 0.42, 0.32))
    c.drawRightString(w - margin - 6, margin + 4,
                      "\u00A9 OpenStreetMap contributors")
    c.restoreState()


def draw_scale_bar(c: canvas.Canvas, bbox: tuple, page_rect: tuple,
                   x: float, y: float):
    """Draw an approximate scale bar."""
    s, w, n, e = bbox
    mid_lat = (s + n) / 2
    m_per_deg = 111320 * math.cos(math.radians(mid_lat))
    bbox_width_m = (e - w) * m_per_deg

    px_min, py_min, px_max, py_max = page_rect
    page_width_pts = px_max - px_min
    m_per_pt = bbox_width_m / page_width_pts

    # Choose a nice round scale bar length
    for bar_m in [100, 200, 500, 1000, 2000, 5000]:
        bar_pts = bar_m / m_per_pt
        if bar_pts > 40 and bar_pts < 150:
            break

    c.saveState()
    c.setStrokeColor(BORDER_COLOR)
    c.setFillColor(TEXT_COLOR)
    c.setLineWidth(1.0)

    # Draw the bar
    c.line(x, y, x + bar_pts, y)
    c.line(x, y - 3, x, y + 3)
    c.line(x + bar_pts, y - 3, x + bar_pts, y + 3)

    # Label
    if bar_m >= 1000:
        label = f"{bar_m // 1000} km"
    else:
        label = f"{bar_m} m"
    c.setFont("Serif", 7)
    c.drawCentredString(x + bar_pts / 2, y + 5, label)

    c.restoreState()


# ---------------------------------------------------------------------------
# Register fonts
# ---------------------------------------------------------------------------

def register_fonts():
    """Register serif fonts for the pirate theme."""
    candidates_bold = [
        ("Serif-Bold", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
        ("Serif-Bold", "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf"),
    ]
    candidates_regular = [
        ("Serif", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
        ("Serif", "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"),
    ]

    for name, path in candidates_bold:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont(name, path))
                break
            except Exception:
                continue
    else:
        # Fallback: just use Helvetica-Bold
        pdfmetrics.registerFontFamily("Serif-Bold", normal="Helvetica-Bold")

    for name, path in candidates_regular:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont(name, path))
                break
            except Exception:
                continue
    else:
        pdfmetrics.registerFontFamily("Serif", normal="Helvetica")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    register_fonts()

    # Page setup
    if ORIENTATION == "landscape":
        page_size = landscape(A4)
    else:
        page_size = A4
    page_w, page_h = page_size
    margin = 8 * mm

    # Compute geographic bounding box
    bbox = compute_bbox_from_center(CENTER_LAT, CENTER_LON, ZOOM)
    s, w, n, e = bbox
    print(f"Bounding box: {s:.4f},{w:.4f} → {n:.4f},{e:.4f}")

    # Fetch OSM data
    osm_data = fetch_osm_data(bbox)

    # Parse into features
    features = parse_features(osm_data)

    # Set up coordinate transform
    map_rect = (margin, margin, page_w - margin, page_h - margin)
    xf = GeoTransform(bbox, map_rect)

    # Create PDF
    print(f"Rendering PDF ({OUTPUT_FILE}) …")
    c = canvas.Canvas(OUTPUT_FILE, pagesize=page_size)
    c.setTitle(TITLE)
    c.setAuthor("PirateMapVectorGen")

    # 1. Parchment background
    c.setFillColor(PARCHMENT_BG)
    c.rect(0, 0, page_w, page_h, fill=1, stroke=0)

    # 2. Draw map features (vector)
    draw_features(c, features, xf)

    # 3. Decorations
    draw_ornate_border(c, page_w, page_h, margin - 4)
    draw_compass_rose(c, page_w - margin - 30, margin + 50, 28)
    draw_legend_box(c, page_w, page_h, TITLE, margin)
    draw_attribution(c, page_w, margin)
    draw_scale_bar(c, bbox, map_rect, margin + 10, margin + 12)

    c.save()
    print(f"Done. Output: {OUTPUT_FILE}")
    print(f"  {len(features)} vector features rendered, fully zoomable.")


if __name__ == "__main__":
    main()