"""Build tools/world.json (country outlines as SVG paths) for the Passport map.

Source: countries.geo.json from github.com/johan/world.geo.json (public domain, Unlicense).
Usage: python3 make_world.py path/to/countries.geo.json
"""
import json, math, os, sys

W = 1000.0
DROP = {"ATA"}  # Antarctica takes space and nobody runs trains there


def keep_part(iso, ring):
    """Leave out map specks that read as stray dots: Russia's Kaliningrad exclave and its small Arctic islands."""
    if iso != "RUS":
        return True
    lons = [a for a, _ in ring]
    lats = [b for _, b in ring]
    lon, lat = sum(lons) / len(lons), sum(lats) / len(lats)
    if 15 < lon < 30:  # Kaliningrad
        return False
    if lat > 70 and max(lons) - min(lons) < 10:  # Franz Josef Land, Severnaya Zemlya, New Siberian Islands, Wrangel
        return False
    return True


def ne1(lon, lat):
    """Natural Earth I projection."""
    l, p = math.radians(lon), math.radians(lat)
    p2 = p * p
    p4 = p2 * p2
    x = l * (0.8707 - 0.131979 * p2 + p4 * (-0.013791 + p4 * (0.003971 * p2 - 0.001529 * p4)))
    y = p * (1.007226 + p2 * (0.015085 + p4 * (-0.044475 + 0.028874 * p2 - 0.005916 * p4)))
    return x, y


def main(src):
    feats = json.load(open(src))["features"]
    x0, _ = ne1(-180, 0)
    x1, _ = ne1(180, 0)
    _, ytop = ne1(0, 84)
    _, ybot = ne1(0, -58)
    k = W / (x1 - x0)
    H = (ytop - ybot) * k
    out = {}
    for f in feats:
        iso = f.get("id")
        if not iso or iso in DROP or iso == "-99":
            continue
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        d = []
        for poly in polys:
            for ring in poly[:1]:  # outer ring only; holes are too small to see
                if not keep_part(iso, ring):
                    continue
                pts, last = [], None
                for lon, lat in ring:
                    x, y = ne1(lon, max(-58, min(84, lat)))
                    X, Y = round((x - x0) * k, 1), round((ytop - y) * k, 1)
                    if last and abs(X - last[0]) + abs(Y - last[1]) < 0.9:
                        continue
                    pts.append((X, Y))
                    last = (X, Y)
                if len(pts) < 3:
                    continue
                d.append("M" + "L".join(f"{x:g} {y:g}" for x, y in pts) + "Z")
        if d:
            out[iso] = {"n": f["properties"]["name"], "d": "".join(d)}
    data = {"w": W, "h": round(H, 1), "c": out}
    dst = os.path.join(os.path.dirname(os.path.abspath(__file__)), "world.json")
    json.dump(data, open(dst, "w"), separators=(",", ":"))
    print(f"wrote {dst}: {len(out)} countries, {os.path.getsize(dst):,} bytes, {W:g}x{H:.0f}")


if __name__ == "__main__":
    main(sys.argv[1])
