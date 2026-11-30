"""
Clear length x width of every office (or any room category) of a floor, written on the plan (owner 2026-11-30:
"صورة توضح طول وعرض كل مكتب").

    python tools/room_dims.py 9                 # offices of floor 9 -> output/takeoff/F09_office_dims.png + .json
    python tools/room_dims.py 8 9 10 --cat office wc

Room polygons come from tools/rooms.py (clear faces of the walls, LOCAL frame, rotation removed so walls are
axis-aligned). For each room two dimension lines are drawn through its widest inner point (pole of inaccessibility):
E-W (width) and N-S (length), from wall face to wall face. A room that is not a rectangle (e.g. the slanted east
facade) also gets its E-W width at its north and south ends, and is marked "irregular".
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from diwan_common import OUT_DIR, all_floors  # noqa: E402

OUT = OUT_DIR / "takeoff"


def _span(poly, p, u):
    """Clear span through p along unit axis u: (a, b) end points on the boundary, or None."""
    from rooms import _first_exit
    r = 60.0
    d1 = _first_exit(poly, p, u, r)
    d2 = _first_exit(poly, p, (-u[0], -u[1]), r)
    if d1 is None or d2 is None:
        return None
    return (p[0] - u[0] * d2, p[1] - u[1] * d2), (p[0] + u[0] * d1, p[1] + u[1] * d1)


def measure(r):
    from shapely.ops import polylabel
    poly = r["_poly"]
    c = polylabel(poly, tolerance=0.01)
    p = (c.x, c.y)
    out = {"id": r["id"], "name": r["name"], "area": round(poly.area, 2), "centre": [round(p[0], 3), round(p[1], 3)]}
    h = _span(poly, p, (1.0, 0.0))
    v = _span(poly, p, (0.0, 1.0))
    if h:
        out["width_EW"] = round(h[1][0] - h[0][0], 2)
        out["_h"] = h
    if v:
        out["length_NS"] = round(v[1][1] - v[0][1], 2)
        out["_v"] = v
    rect = poly.area / poly.minimum_rotated_rectangle.area
    x0, y0, x1, y1 = poly.bounds
    out["irregular"] = rect < 0.97
    if out["irregular"]:
        ends = []
        for y in (y1 - 0.15, y0 + 0.15):
            s = _span(poly, (p[0], y), (1.0, 0.0)) if poly.contains(__import__("shapely").geometry.Point(p[0], y)) else None
            if s:
                ends.append({"y": round(y, 2), "width": round(s[1][0] - s[0][0], 2), "_s": s})
        out["ends"] = ends
    return out


def run(n, cats=("office",)):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import rooms as R
    import snap
    fl = next(f for f in all_floors() if f.floor_no == n)
    res = R.analyze_floor(fl)
    rs = [r for r in res["rooms"] if r["category"] in cats]
    rs.sort(key=lambda r: (int(re.sub(r"\D", "", r["name"]) or 999), r["id"]))
    M = [measure(r) for r in rs]
    polys = [r["_poly"] for r in res["rooms"]]
    x0 = min(p.bounds[0] for p in polys) - 1
    y0 = min(p.bounds[1] for p in polys) - 1
    x1 = max(p.bounds[2] for p in polys) + 1
    y1 = max(p.bounds[3] for p in polys) + 1
    z = (x0, y0, x1, y1)
    fig, ax = plt.subplots(figsize=((x1 - x0) * 1.15 + 4, (y1 - y0) * 1.15))
    snap.arch_draw(ax, n, z, layers=["W", "WIN", "Etabs-col", "ST"], texts=False, lw=0.5)
    for ln in ax.get_lines():
        ln.set_alpha(0.55)
    from matplotlib.patches import Polygon as MPoly
    for r, m in zip(rs, M):
        g = r["_poly"]
        for gg in getattr(g, "geoms", [g]):
            ax.add_patch(MPoly(list(gg.exterior.coords), closed=True, fc="#fff3cd", ec="#b8860b", lw=0.8, alpha=0.55, zorder=3))
        kw = dict(arrowprops=dict(arrowstyle="<|-|>", color="#c0392b", lw=1.2, shrinkA=0, shrinkB=0), zorder=8)
        if "_h" in m:
            a, b = m["_h"]
            ax.annotate("", a, b, **kw)
            ax.text((a[0] + b[0]) / 2, a[1] + 0.12, f"{m['width_EW']:.2f}", ha="center", va="bottom", fontsize=10,
                    color="#c0392b", fontweight="bold", zorder=9, bbox=dict(boxstyle="round,pad=0.1", fc="white", ec="none", alpha=0.9))
        if "_v" in m:
            a, b = m["_v"]
            kw2 = dict(kw)
            kw2["arrowprops"] = dict(kw["arrowprops"], color="#1f4fd6")
            ax.annotate("", a, b, **kw2)
            ax.text(a[0] + 0.12, (a[1] + b[1]) / 2 - 0.6, f"{m['length_NS']:.2f}", ha="left", va="center", fontsize=10, rotation=90,
                    color="#1f4fd6", fontweight="bold", zorder=9, bbox=dict(boxstyle="round,pad=0.1", fc="white", ec="none", alpha=0.9))
        for e in m.get("ends", []):
            a, b = e["_s"]
            ax.plot([a[0], b[0]], [a[1], b[1]], color="#c0392b", lw=0.8, ls="--", zorder=8)
            ax.text(b[0] - 0.1, a[1], f"{e['width']:.2f}", ha="right", va="center", fontsize=8, color="#c0392b", zorder=9,
                    bbox=dict(boxstyle="round,pad=0.08", fc="white", ec="none", alpha=0.9))
        num = re.sub(r"\D", "", m["name"])
        cx, cy = m["centre"]
        ax.text(cx + 0.35, cy - 0.45, f"Office {num}\n{m['area']:.2f} m2" + ("\n(irregular)" if m["irregular"] else ""),
                ha="left", va="top", fontsize=9, fontweight="bold", color="#5d4037", zorder=9,
                bbox=dict(boxstyle="round,pad=0.15", fc="#fffde7", ec="#b8860b", lw=0.6))
    from matplotlib.lines import Line2D
    hs = [Line2D([0], [0], color="#c0392b", lw=2, label="width E-W (clear, wall face to wall face)"),
          Line2D([0], [0], color="#1f4fd6", lw=2, label="length N-S (clear)"),
          Line2D([0], [0], color="#c0392b", lw=1, ls="--", label="width at the north / south end (irregular room)")]
    ax.legend(handles=hs, loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=11, frameon=False)
    ax.set_title(f"FLOOR {n} ({res['level']:+.2f})  -  clear dimensions of the {len(M)} offices (m)", fontsize=14)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_aspect("equal")
    OUT.mkdir(parents=True, exist_ok=True)
    png = OUT / f"F{n:02d}_office_dims.png"
    fig.savefig(png, dpi=110, bbox_inches="tight")
    plt.close(fig)
    clean = [{k: v for k, v in m.items() if not k.startswith("_")} for m in M]
    for m in clean:
        m["ends"] = [{k: v for k, v in e.items() if not k.startswith("_")} for e in m.get("ends", [])]
    (OUT / f"F{n:02d}_office_dims.json").write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
    for m in clean:
        print(m["name"], m.get("width_EW"), "x", m.get("length_NS"), m["area"], "irregular" if m["irregular"] else "", m["ends"] or "")
    return png


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("floors", nargs="+", type=int)
    ap.add_argument("--cat", nargs="+", default=["office"])
    a = ap.parse_args(argv)
    for n in a.floors:
        run(n, tuple(a.cat))


if __name__ == "__main__":
    main()
