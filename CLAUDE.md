# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A single-script Python tool that generates pirate-themed vector PDF maps using real OpenStreetMap data via the Overpass API and renders them with reportlab.

## Commands

This project uses `uv` for dependency management.

```bash
# Install dependencies
uv sync

# Run the map generator (default: Copenhagen area)
uv run main.py

# Generate a map for a specific location
uv run main.py --lat 48.8566 --lon 2.3522 --name "Paris" --zoom 14

# Full options
uv run main.py --lat <lat> --lon <lon> --zoom <14-17> --name "Title" --output map.pdf --orientation portrait
```

## Architecture

All code lives in `main.py` (single-file). The pipeline:

1. **Geo/projection** — `mercator_project()` / `compute_bbox_from_center()`: converts lat/lon + zoom level into a geographic bounding box using Web Mercator projection.
2. **OSM fetch** — `fetch_osm_data()` / `overpass_query()`: queries the Overpass API with a compound QL query fetching roads, water, buildings, parks, railways in one request.
3. **Parse** — `parse_features()`: converts raw Overpass JSON into `Feature` dataclass instances, categorizing ways by their OSM tags.
4. **Transform** — `GeoTransform`: callable class that maps `(lat, lon)` → PDF page coordinates (points), using Mercator projection normalized to the bounding box and page rect.
5. **Render** — `draw_features()`: draws all features as native PDF vector paths via reportlab canvas, in layered order (water → parks → buildings → paths → roads → railway).
6. **Decorations** — separate draw functions for compass rose, ornate border, title cartouche, scale bar, and attribution.

The output is a vector PDF (crisp at any zoom), defaulting to A4 landscape at `pirate_map.pdf`.

## Key Notes

- The tile cache directory (`.tile_cache/`) is present but unused — the current implementation is fully vector-based with no raster tiles.
- Font registration (`register_fonts()`) tries DejaVu/Liberation serif fonts from system paths, falling back to Helvetica.
- Zoom levels ~12–17 work well; higher zoom = smaller geographic area = more detail.
- OSM attribution (`© OpenStreetMap contributors`) is required by usage policy and drawn automatically.
