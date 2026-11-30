"""
Plaster takeoff of one floor for REVIEW, face by face: a plan image with every plastered wall face numbered
and an Excel with one row per face in the same numbering (owner's request 2026-11-29: "حصر محارة ... مرفق
بصور و شيت اكسل"; same review format as tools/takeoff_sheet.py for masonry).

    python tools/plaster_sheet.py 2          # -> output/takeoff/F02_plaster.png + F02_plaster.xlsx + F02_plaster.json
    python tools/plaster_sheet.py 2 5 6      # several floors

Needs output/plan/Fnn.json (python tools/read_plan.py) for the parameters and the excluded lift front wall; the
room polygons and their tagged boundary are re-read with tools/rooms.py (a few seconds per floor).

How a face is found: the boundary of every plastered room (rooms.py polygon) is sampled every 2.5 cm and each
sample is tagged with what it runs along (wall / concrete / door / window / glazing / opening / virtual line);
consecutive samples in the same direction form one FACE; jogs shorter than 0.30 m are merged into the face before.
Facade faces come the same way from the outline of the indoor rooms (the inner line of the facade walls).

Owner rules (docs/owner_answers.md, 2026-11-27), all in Params of read_plan.py:
  * plaster band per room: from 0.10 above the floor up to the clear height under the slab at the room
    (3.20 - slab/beam depth there, tools/masonry_heights.py) -> rooms / offices / shops / stairs / service rooms;
    corridor + lift lobby: 0.10 bottom and 0.40 top (suspended ceiling);  bathrooms: NO internal plaster;
    NO ceiling plaster anywhere.
  * openings are deducted where they overlap the plaster band: door 2.30, lift landing opening 2.30,
    door + glass assembly 2.30, window from the sill (1.00 on floors 2 and 5, 0 elsewhere) to the slab,
    service window 0.80 x 0.60; full-height glazing / curtain wall / curved glass corners are not plastered
    (not in the gross).
  * one duct service door 0.60 x 0.80 per shaft, deducted on the plastered face outside the duct.
  * lift front wall under the beam is out (later) -> its lobby face is not plastered now.
  * facade: plaster over the full storey 3.20 minus windows (sill .. masonry top), doors 2.30, curtain walls.
Assumptions to confirm (flagged in the Excel): lift lobby = corridor, stairs = rooms, lift shaft and ducts are not
plastered inside, plaster height of a room taken under the slab at the room centre.
"""
import argparse
import json
import math
import sys
from collections import defaultdict
from dataclasses import fields
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from diwan_common import OUT_DIR  # noqa: E402

OUT = OUT_DIR / "takeoff"
PLAN = OUT_DIR / "plan"
BAND = 1.5          # numbering: north to south in 1.5 m bands, west to east inside a band
MIN_RUN = 0.30      # m: a jog shorter than this is merged into the face before it
ANG_TOL = 10.0      # deg: samples within this of the face start direction stay in the face
SOLID = ("wall", "column", "solid_try", "extension", "mass", "shaft")
CONC = ("column", "solid_try")
GROUP = {"office": "room", "service": "room", "stair": "room", "corridor": "corridor", "lobby": "corridor", "wc": "none"}
GROUP_AR = {"room": "مكاتب / غرف / سلالم (−10 سم أسفل)", "corridor": "طرقة وبهو مصعد (−10 أسفل، −40 أعلى)",
            "external": "واجهات خارجية"}
CAT_AR = {"office": "مكتب", "service": "غرفة خدمات", "stair": "سلم", "corridor": "طرقة", "lobby": "بهو المصعد"}
COL = {"room": "#1f5fbf", "corridor": "#d9730d", "external": "#c0392b"}


def _params(d):
    from read_plan import Params
    names = {f.name for f in fields(Params)}
    kw = {k: (tuple(v) if isinstance(v, list) else v) for k, v in d["params"].items() if k in names}
    return Params(**kw)


def _ang(a, b):
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def _adiff(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _samples(ring_coords, step):
    out = []
    for a, b in zip(ring_coords, ring_coords[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-9:
            continue
        n = max(1, int(math.ceil(L / step)))
        ang = _ang(a, b)
        for k in range(n):
            t0, t1 = k / n, (k + 1) / n
            p0 = (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0)
            p1 = (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1)
            out.append({"p0": p0, "p1": p1, "m": ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2), "dl": L / n, "ang": ang})
    return out


class Tagger:
    """Tags a boundary sample with what it runs along (same rule as rooms.boundary_breakdown) and resolves the
    opening it is: door / door in glazing / assembly / lift opening / masonry window / service window / glass."""

    def __init__(self, rr, d, P, lift_front_lines, conc=None):
        import rooms as rmm
        from shapely.geometry import LineString, Point
        from shapely.strtree import STRtree
        self.rmm, self.Point, self.LineString = rmm, Point, LineString
        self.Pr = rr["_P"]
        self.tree = STRtree([p[0] for p in self.Pr])
        self.prio = {k: i for i, k in enumerate(rmm.KIND_PRIORITY)}
        op = d["openings"]
        self.doors = {x["id"]: x for x in op["doors"]}
        self.P = P
        self.win_geo = []
        for w in op["windows"]:
            g = self._wgeom(w)
            if g is not None:
                self.win_geo.append((w, g))
        self.asm_geo = [(a, LineString(a["ends"])) for a in op.get("assemblies", []) if a.get("ends")]
        self.lift_front = lift_front_lines
        self.conc_b = conc.boundary if conc is not None else None

    @staticmethod
    def _wgeom(w):
        from shapely.geometry import LineString
        if w["shape"] == "arc" and w.get("center"):
            cx, cy = w["center"]
            (ax, ay), (bx, by) = w["ends"]
            r = w.get("radius_mid") or math.hypot(ax - cx, ay - cy)
            a0, a1 = math.atan2(ay - cy, ax - cx), math.atan2(by - cy, bx - cx)
            sw = (a1 - a0) % (2 * math.pi)
            if sw > math.pi:
                sw -= 2 * math.pi
            return LineString([(cx + r * math.cos(a0 + sw * i / 24), cy + r * math.sin(a0 + sw * i / 24)) for i in range(25)])
        if w.get("ends") and len(w["ends"]) >= 2:
            return LineString([tuple(p) for p in w["ends"]])
        return None

    def kind(self, m):
        pt = self.Point(m)
        best = None
        for j in self.tree.query(pt.buffer(0.04)):
            geom, kind, ref = self.Pr[j]
            dd = geom.distance(pt) if geom.geom_type != "Polygon" else (geom.exterior.distance(pt) if not geom.contains(pt) else 0.0)
            key = (round(dd, 3), self.prio.get(kind, 99))
            if dd <= 0.035 and (best is None or key < best[0]):
                best = (key, kind, ref)
        if best is not None and best[1] == "slab_edge" and str(best[2]).startswith("try-outline:"):
            gl = [self.Pr[j] for j in self.tree.query(pt.buffer(self.rmm.GLASS_OVER_OUTLINE))
                  if self.Pr[j][1] == "glazing" and self.Pr[j][0].distance(pt) <= self.rmm.GLASS_OVER_OUTLINE]
            if gl:
                best = (best[0], "glazing", gl[0][2])
        return (None, None) if best is None else (best[1], best[2])

    def classify(self, m, internal_corridor=False):
        """-> (cls, ref): cls in solid / conc / door / asm / open / win / svc / glass / liftfront / none."""
        k, ref = self.kind(m)
        pt = self.Point(m)
        if self.conc_b is not None and self.conc_b.distance(pt) <= 0.03 and k != "opening":
            return "conc", "STR"          # face of a structural column / shear wall / core (concrete)
        if k in SOLID:
            if internal_corridor and any(g.distance(pt) <= tol for g, tol in self.lift_front):
                return "liftfront", None
            return ("conc" if k in CONC else "solid"), ref
        if k == "door":
            dr = self.doors.get(ref, {})
            if "no masonry" in (dr.get("host_type") or ""):
                return "glass", ref
            if dr.get("in_assembly"):
                return "asm", dr["in_assembly"]
            return "door", ref
        if k == "opening":
            return "open", ref
        if k == "glazing":
            for a, g in self.asm_geo:
                if g.distance(pt) <= 0.40:
                    return "asm", a["id"]
            best = min(((g.distance(pt), w) for w, g in self.win_geo), key=lambda t: t[0], default=(9, None))
            if best[0] <= 0.40:
                w = best[1]
                if w["kind"] == "window in masonry opening" and not w.get("in_assembly"):
                    import read_plan as rp
                    return ("svc" if rp.is_service_window(w["width"], self.P) else "win"), w["id"]
                if w.get("in_assembly"):
                    return "asm", w["in_assembly"]
                return "glass", w["id"]
            return "glass", ref
        return "none", k or "unresolved"


def _runs(S, cyclic=True):
    """Group boundary samples into straight faces (a closed ring is rotated so a face does not wrap round its start)."""
    if not S:
        return []
    n = len(S)
    start = 0
    for i in range(n if cyclic else 0):
        if _adiff(S[i]["ang"], S[i - 1]["ang"]) > ANG_TOL:
            start = i
            break
    S = S[start:] + S[:start]
    runs, cur = [], [S[0]]
    for s in S[1:]:
        if _adiff(s["ang"], cur[0]["ang"]) <= ANG_TOL:
            cur.append(s)
        else:
            runs.append(cur)
            cur = [s]
    runs.append(cur)
    # merge short jogs into the face before (wrap round); keep the main direction of the longer face
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for i, r in enumerate(runs):
            if sum(s["dl"] for s in r) < MIN_RUN:
                j = i - 1 if i > 0 else (len(runs) - 1 if cyclic else 1)
                if j == i:
                    break
                runs[j] = runs[j] + r if j < i or cyclic else r + runs[j]
                del runs[i]
                changed = True
                break
    return runs


def _face(run, tagger, corridor):
    L = defaultdict(float)
    refs = defaultdict(lambda: defaultdict(float))
    main = max(_split_dir(run), key=lambda q: sum(s["dl"] for s in q))
    for s in run:
        c, ref = tagger.classify(s["m"], internal_corridor=corridor)
        s["cls"] = c
        L[c] += s["dl"]
        if ref is not None:
            refs[c][ref] += s["dl"]
    return {"L": dict(L), "refs": {k: dict(v) for k, v in refs.items()},
            "p0": main[0]["p0"], "p1": main[-1]["p1"], "pts": [run[0]["p0"]] + [s["p1"] for s in run]}


def _split_dir(run):
    out, cur = [], [run[0]]
    for s in run[1:]:
        if _adiff(s["ang"], cur[-1]["ang"]) <= 1.0:
            cur.append(s)
        else:
            out.append(cur)
            cur = [s]
    out.append(cur)
    return out


def _overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def _deduct(f, band, P, sill, win_top, win_w):
    """Deductions (m2) of one face for its plaster band [b0, b1]."""
    b0, b1 = band
    L = f["L"]
    door = L.get("door", 0.0) * _overlap(0.0, P.door_h, b0, b1)
    asm = L.get("asm", 0.0) * _overlap(0.0, P.door_h, b0, b1)
    opn = L.get("open", 0.0) * _overlap(0.0, P.open_h, b0, b1)
    win = L.get("win", 0.0) * _overlap(sill, win_top, b0, b1)
    svc = 0.0
    for wid, l in f["refs"].get("svc", {}).items():
        w = win_w.get(wid) or P.svc_window[0]
        svc += min(l * (b1 - b0), P.svc_window[0] * P.svc_window[1] * min(1.0, l / w))
    return door, win + svc, asm + opn


def _gross_len(f):
    L = f["L"]
    return sum(L.get(k, 0.0) for k in ("solid", "conc", "door", "asm", "open", "win", "svc"))


def _openings_txt(f, d):
    out = []
    names = {"door": "باب", "asm": "باب+زجاج", "open": "فتحة مصعد", "win": "شباك", "svc": "شباك خدمة"}
    for c in ("door", "asm", "open", "win", "svc"):
        for ref, l in sorted(f["refs"].get(c, {}).items()):
            if l >= 0.05:
                out.append(f"{names[c]} {ref.replace(d['floor'] + '-', '')} ({l:.2f})")
    return "، ".join(out)


def build(n):
    import masonry_heights as mh
    import rooms as rmm
    from shapely.geometry import LineString, Point
    d = json.loads((PLAN / f"F{n:02d}.json").read_text(encoding="utf-8"))
    P = _params(d)
    rr = rmm.analyze_floor(n)
    rj = {r["id"]: r for r in d["rooms"]["rooms"]}
    polys = {r["id"]: r["_poly"] for r in rr["rooms"] if r.get("_poly") is not None}
    for r in rr["rooms"]:          # same reader, same ids: check it
        if r["id"] in rj and (rj[r["id"]]["name"] != r["name"] or abs(rj[r["id"]]["area"] - r["area"]) > 0.05):
            raise SystemExit(f"{r['id']}: rooms.py result differs from {d['floor']}.json - run read_plan.py {n} first")
    HW = mh.wall_heights(n, d["walls"]["records"], d["structure"]["elements"])
    if HW.get("_plan") is None:
        HW = None
    recs = {w["id"]: w for w in d["walls"]["records"]}
    lf = []
    for wid in d["preliminary"].get("masonry_excluded", {}).get("lift_front_later", []):
        w = recs.get(wid)
        if w:
            lf.append((LineString([(w["x1"], w["y1"]), (w["x2"], w["y2"])]), (w.get("thickness") or 0.3) / 2 + 0.06))
    # structural columns / shear walls / cores of this floor (owner: only what is DRAWN in the structural is concrete,
    # and it exists on site even where the architectural does not draw it): cut them out of the rooms, so a column
    # standing into a room adds its own plastered faces, and tag every face sample on them as concrete
    conc = None
    if HW:
        from shapely.affinity import translate
        from shapely.ops import unary_union
        dx, dy = HW["_shift"]
        cg = [translate(c["_poly"], -dx, -dy) for c in HW["_plan"]["columns"]]
        leg = next((w for w in d["preliminary"].get("masonry_walls", []) if w["id"] == "LIFT-C"), None)
        if cg:
            conc = unary_union(cg)
            if leg:      # long leg of the lift C core = masonry (owner)
                conc = conc.difference(LineString([(leg["x1"], leg["y1"]), (leg["x2"], leg["y2"])])
                                       .buffer((leg.get("thickness") or 0.3) / 2 + 0.02, cap_style=2))
    str_cut = {}
    if conc is not None:
        for rid, pg in list(polys.items()):
            r = rj.get(rid)
            if r is None or not r.get("indoor") or not pg.intersects(conc):
                continue
            a = pg.intersection(conc).area
            if a < 0.005:
                continue
            q = pg.difference(conc).buffer(-0.005, join_style=2).buffer(0.005, join_style=2)
            if q.geom_type != "Polygon":
                q = max(q.geoms, key=lambda g: g.area)
            polys[rid] = q
            str_cut[rid] = round(a, 3)
    T = Tagger(rr, d, P, lf, conc)
    win_w = {w["id"]: w["width"] for w in d["openings"]["windows"]}
    sill = P.window_sill if n in P.sill_floors else 0.0
    if n in P.sill_floors and not sill:
        sill = P.sill_on_those
    step = rmm.SEG_STEP

    internal, notplast = [], defaultdict(float)
    room_info = {}
    for rid, pg in polys.items():
        r = rj.get(rid)
        if r is None or not r.get("indoor"):
            continue
        cat = r["category"]
        grp = GROUP.get(cat)
        if grp is None:          # lift, shaft, void ... : not plastered inside (assumption, flagged)
            if cat in ("lift", "shaft"):
                notplast[cat] += pg.length
            continue
        if grp == "none":
            notplast["wc"] += sum(r["boundary"].get(k, 0.0) for k in SOLID)
            continue
        base = mh.height_at(HW, *r["centroid"]) if HW and r.get("centroid") else None
        base = base if base is not None else P.H_p
        band = (P.plaster_ded_room, base) if grp == "room" else (P.plaster_ded_room, base - (P.plaster_ded_corridor - P.plaster_ded_room))
        room_info[rid] = {"name": r["name"], "cat": cat, "grp": grp, "base": base, "band": band}
        rings = [pg.exterior] + list(pg.interiors)
        for ri, ring in enumerate(rings):
            for run in _runs(_samples(list(ring.coords), step)):
                f = _face(run, T, corridor=(grp == "corridor"))
                f.update(room=rid, grp=grp, band=band, ring=ri)
                for c in ("glass", "none", "liftfront"):
                    notplast[f"{grp}:{c}"] += f["L"].get(c, 0.0)
                if _gross_len(f) < 0.05:
                    continue
                # label point: middle of the main direction, 0.35 m inside the room
                mx, my = (f["p0"][0] + f["p1"][0]) / 2, (f["p0"][1] + f["p1"][1]) / 2
                Lm = math.hypot(f["p1"][0] - f["p0"][0], f["p1"][1] - f["p0"][1]) or 1e-9
                nx, ny = -(f["p1"][1] - f["p0"][1]) / Lm, (f["p1"][0] - f["p0"][0]) / Lm
                if not pg.contains(Point(mx + nx * 0.05, my + ny * 0.05)):
                    nx, ny = -nx, -ny
                f["nrm"] = (nx, ny)
                f["lab"] = (mx + nx * 0.40, my + ny * 0.40)
                internal.append(f)

    # facade: every stretch of an indoor room's boundary (bathrooms, stairs, service rooms included) whose other side
    # is OUTSIDE - open air (terrace, planter) or nothing - probed 0.06 .. 0.90 m out across the wall
    from shapely.strtree import STRtree
    external = []
    allp = [(rid, pg) for rid, pg in polys.items() if rid in rj]
    rtree = STRtree([pg for _, pg in allp])
    H_f = P.H_f
    win_top_ext = sill + P.win_h if sill else P.H_m

    from shapely.ops import unary_union
    env = unary_union([pg for _, pg in allp]).buffer(0.5, join_style=2).buffer(-0.5, join_style=2)   # rooms + walls

    def outside(m, nrm):
        for k in range(1, 16):
            q = Point(m[0] + nrm[0] * 0.06 * k, m[1] + nrm[1] * 0.06 * k)
            for j in rtree.query(q):
                rid, pg = allp[j]
                if pg.contains(q):
                    return not rj[rid].get("indoor")
        return not env.contains(q)          # no room within 0.90 m: outside the building, or inside a wall body

    for rid, pg in polys.items():
        r = rj.get(rid)
        if r is None or not r.get("indoor"):
            continue
        S = _samples(list(pg.exterior.coords), step)
        for s in S:
            ux, uy = s["p1"][0] - s["p0"][0], s["p1"][1] - s["p0"][1]
            Ls = math.hypot(ux, uy) or 1e-9
            nx, ny = uy / Ls, -ux / Ls
            if pg.contains(Point(s["m"][0] + nx * 0.01, s["m"][1] + ny * 0.01)):
                nx, ny = -nx, -ny
            s["out"] = (nx, ny)
            s["ext"] = outside(s["m"], (nx, ny))
        if not any(s["ext"] for s in S):
            continue
        if all(s["ext"] for s in S):
            stretches = [S]
            cyc = True
        else:
            k0 = next(i for i in range(len(S)) if not S[i]["ext"])
            S2 = S[k0:] + S[:k0]
            stretches, cur = [], []
            for s in S2:
                if s["ext"]:
                    cur.append(s)
                elif cur:
                    stretches.append(cur)
                    cur = []
            if cur:
                stretches.append(cur)
            cyc = False
        for st_ in stretches:
            for run in (_runs(st_) if cyc else _runs(st_, cyclic=False)):
                f = _face(run, T, corridor=False)
                f.update(room=None, host=rid, grp="external", band=(0.0, H_f), ring=0)
                for c in ("glass", "none"):
                    notplast[f"external:{c}"] += f["L"].get(c, 0.0)
                if _gross_len(f) < 0.05:
                    continue
                mid = run[len(run) // 2]
                mx, my = (f["p0"][0] + f["p1"][0]) / 2, (f["p0"][1] + f["p1"][1]) / 2
                f["nrm"] = mid["out"]
                f["lab"] = (mx + mid["out"][0] * 0.80, my + mid["out"][1] * 0.80)
                external.append(f)

    # duct service doors 60x80: one per shaft, on the plastered face outside it (prefer corridor / room faces)
    shafts = [(rid, polys[rid]) for rid, r in rj.items() if r.get("category") == "shaft" and rid in polys]
    sd_area = P.shaft_door[0] * P.shaft_door[1] if P.shaft_door else 0.0
    sd_log = []
    for sid, sp in shafts:
        zone = sp.buffer(0.45)
        best = None
        for f in internal:
            ln = LineString(f["pts"])
            if not ln.intersects(zone):
                continue
            sh = ln.intersection(zone).length
            if sh >= 0.55 and (best is None or sh > best[0]):
                best = (sh, f)
        if best is None:
            near = [(polys[o].boundary.intersection(zone).length, rj[o]) for o in polys
                    if o in rj and o != sid and rj[o].get("indoor") and rj[o]["category"] not in ("shaft",)]
            near = [t for t in near if t[0] >= 0.3]
            who = max(near, key=lambda t: t[0])[1] if near else None
            sd_log.append({"shaft": sid, "face": None,
                           "note": f"يطل على {who['name'] if who else 'لا شيء'} (بلا محارة) — لم يُخصم من المحارة"})
            continue
        f = best[1]
        f.setdefault("shaft_doors", []).append(sid)
        sd_log.append({"shaft": sid, "face": f, "note": None})

    # numbering
    def key(f):
        return (-math.floor(f["lab"][1] / BAND), f["lab"][0], -f["lab"][1])
    internal.sort(key=key)
    external.sort(key=key)
    rows = []
    for i, f in enumerate(internal + external):
        ext = f["grp"] == "external"
        f["no"] = f"E{i - len(internal) + 1}" if ext else str(i + 1)
        b0, b1 = f["band"]
        H = round(b1 - b0, 3)
        Lg = round(_gross_len(f), 3)
        top = win_top_ext if ext else room_info[f["room"]]["base"]     # window void: sill .. slab soffit (inside)
        dd, dw, do = _deduct(f, f["band"], P, sill, top, win_w)
        dsd = sd_area * len(f.get("shaft_doors", []))
        notes = []
        if f["L"].get("conc", 0) >= 0.05:
            notes.append(f"منه {f['L']['conc']:.2f} م وجه خرسانة")
        if f.get("shaft_doors"):
            notes.append(f"باب دكت 60×80 × {len(f['shaft_doors'])}")
        for c, lab in (("glass", "زجاج بالارتفاع الكامل"), ("liftfront", "حائط واجهة المصعد (لاحقًا)")):
            if f["L"].get(c, 0) >= 0.05:
                notes.append(f"غير محسوب: {lab} {f['L'][c]:.2f} م")
        rows.append({"no": f["no"], "room_id": f["room"],
                     "room": room_info[f["room"]]["name"] if f["room"] else rj[f["host"]]["name"],
                     "place": CAT_AR.get(room_info[f["room"]]["cat"], "") if f["room"] else "واجهة",
                     "group": f["grp"], "length": Lg, "conc_len": round(f["L"].get("conc", 0.0), 3),
                     "solid_len": round(f["L"].get("solid", 0.0) + f["L"].get("conc", 0.0), 3),
                     "height": H, "gross": round(Lg * H, 3), "ded_door": round(dd, 3), "ded_window": round(dw, 3),
                     "ded_other": round(do, 3), "ded_shaft_door": round(dsd, 3),
                     "net": round(Lg * H - dd - dw - do - dsd, 3), "openings": _openings_txt(f, d),
                     "note": "؛ ".join(notes), "x1": f["p0"][0], "y1": f["p0"][1], "x2": f["p1"][0], "y2": f["p1"][1],
                     "lab": f["lab"], "pts": f["pts"], "nrm": f["nrm"]})
    meta = {"floor": d["floor"], "level": d["level"], "params": d["params"], "sill": sill,
            "rooms": room_info, "structural_cut_m2": str_cut, "_conc": conc, "not_plastered_m": {k: round(v, 2) for k, v in notplast.items() if v >= 0.01},
            "shaft_doors": [{"shaft": s["shaft"], "face": s["face"]["no"] if s["face"] else None, "note": s["note"]}
                            for s in sd_log],
            "read_plan_prelim": {k: d["preliminary"]["plaster"].get(k) for k in
                                 ("internal_walls_m2", "internal_total_m2", "shaft_doors_m2")}
            | {"external_m2": d["preliminary"]["plaster"]["external"]["area_m2"]}}
    return d, rows, meta, rr


def image(n, d, rows, meta, rr, out_png):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch, Polygon as MPoly
    import snap
    xs = [v for w in d["walls"]["records"] for v in (w["x1"], w["x2"])]
    ys = [v for w in d["walls"]["records"] for v in (w["y1"], w["y2"])]
    z = (min(xs) - 1.5, min(ys) - 1.5, max(xs) + 1.5, max(ys) + 1.5)
    W, H = z[2] - z[0], z[3] - z[1]
    fig, ax = plt.subplots(figsize=(W * 1.25 + 5, H * 1.25))
    snap.arch_draw(ax, n, z, layers=["W", "WIN", "Etabs-col", "ST"], texts=False, lw=0.35)
    for ln in ax.get_lines():
        ln.set_alpha(0.75)
    rj = {r["id"]: r for r in d["rooms"]["rooms"]}
    fill = {"room": "#dce9fb", "corridor": "#fde5cc", "none": "#e6e6e6"}
    for r in rr["rooms"]:
        q = rj.get(r["id"])
        if q is None or not q.get("indoor") or r.get("_poly") is None:
            continue
        grp = GROUP.get(q["category"], "skip")
        fc = fill.get(grp, "#f0f0f0")
        pg = r["_poly"]
        for gg in getattr(pg, "geoms", [pg]):
            ax.add_patch(MPoly(list(gg.exterior.coords), closed=True, fc=fc, ec="none", alpha=0.6, zorder=1,
                               hatch="xx" if grp in ("none", "skip") else None))
    cg = meta.get("_conc")
    for gg in (getattr(cg, "geoms", [cg]) if cg is not None else []):
        if gg.geom_type == "Polygon":
            ax.add_patch(MPoly(list(gg.exterior.coords), closed=True, fc="#9b59b6", ec="#6c3483", alpha=0.35, hatch="////",
                               lw=0.6, zorder=3))
    for r in rows:
        col = COL[r["group"]]
        nx, ny = r["nrm"]
        off = 0.12 if r["group"] != "external" else 0.15
        pts = [(x + nx * off, y + ny * off) for x, y in r["pts"]]
        ax.plot([p[0] for p in pts], [p[1] for p in pts], color=col, lw=1.6, alpha=0.9, zorder=6, solid_capstyle="butt")
        ax.text(r["lab"][0], r["lab"][1], r["no"], fontsize=6.5 if r["group"] != "external" else 8, ha="center", va="center",
                color=col, fontweight="bold", zorder=8,
                bbox=dict(boxstyle="round,pad=0.10", fc="white", ec=col, lw=0.5, alpha=0.95))
    pr = {r["id"]: r for r in rr["rooms"]}
    for s in meta["shaft_doors"]:
        c = rj.get(s["shaft"], {}).get("centroid")
        if c:
            ax.plot([c[0]], [c[1]], marker="s", ms=6, mfc="#ff9800" if s["face"] else "#bbbbbb", mec="black", mew=0.5, zorder=9)
    hs = [Line2D([0], [0], color=COL["room"], lw=3, label="internal face: offices / rooms / stairs (band 0.10 .. slab)"),
          Line2D([0], [0], color=COL["corridor"], lw=3, label="internal face: corridor / lift lobby (0.10 .. slab - 0.40)"),
          Line2D([0], [0], color=COL["external"], lw=3, label="facade face E1.. (full storey 3.20)"),
          Patch(fc=fill["none"], hatch="xx", label="bathroom / lift shaft / duct: NOT plastered"),
          Patch(fc="#9b59b6", ec="#6c3483", alpha=0.35, hatch="////", label="structural column / shear wall (its faces are plastered)"),
          Line2D([0], [0], marker="s", ms=7, mfc="#ff9800", mec="black", lw=0, label="duct service door 60x80 (deducted)"),
          Line2D([0], [0], marker="s", ms=7, mfc="#bbbbbb", mec="black", lw=0, label="duct door on an unplastered room")]
    ax.legend(handles=hs, loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=11, frameon=False)
    ni = sum(1 for r in rows if r["group"] != "external")
    ti = sum(r["net"] for r in rows if r["group"] != "external")
    te = sum(r["net"] for r in rows if r["group"] == "external")
    ax.set_title(f"FLOOR {n}  ({d['level']:+.2f})  -  plaster takeoff: internal faces 1..{ni} = {ti:.2f} m2, "
                 f"facade E1..E{len(rows) - ni} = {te:.2f} m2  (same order as the Excel)", fontsize=14)
    ax.set_xlim(z[0], z[2])
    ax.set_ylim(z[1], z[3])
    ax.set_aspect("equal")
    fig.savefig(out_png, dpi=110, bbox_inches="tight")
    plt.close(fig)


def workbook(n, d, rows, meta, out_xlsx):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    thin = Side(style="thin", color="999999")
    B = Border(left=thin, right=thin, top=thin, bottom=thin)
    hdr = PatternFill("solid", fgColor="DDEBF7")
    totf = PatternFill("solid", fgColor="FFF2CC")
    P = d["params"]
    wb = Workbook()

    def sheet(ws, title, note, rr, with_room):
        ws.sheet_view.rightToLeft = True
        ws["A1"] = title
        ws["A1"].font = Font(bold=True, size=13)
        ws["A2"] = note
        ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells("A2:O2")
        ws.row_dimensions[2].height = 60
        cols = ["م (على الصورة)", "المكان", "النوع", "طول الوجه (م)", "منه خرسانة (م)", "ارتفاع المحارة (م)",
                "المساحة الإجمالية (م²)", "خصم الأبواب (م²)", "خصم الشبابيك (م²)", "خصم فتحات المصعد وأبواب الزجاج (م²)",
                "خصم باب الدكت 60×80 (م²)", "الصافي (م²)", "الفتحات على الوجه (العرض م)", "ملاحظة", "رقم الغرفة"]
        r0 = 4
        for j, c in enumerate(cols, 1):
            cell = ws.cell(r0, j, c)
            cell.font = Font(bold=True)
            cell.fill = hdr
            cell.border = B
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[r0].height = 45
        for i, r in enumerate(rr, 1):
            k = r0 + i
            vals = [r["no"], r["room"], r["place"], r["length"], r["conc_len"], r["height"], None, r["ded_door"],
                    r["ded_window"], r["ded_other"], r["ded_shaft_door"], None, r["openings"], r["note"], r["room_id"] or ""]
            for j, v in enumerate(vals, 1):
                c = ws.cell(k, j, v)
                c.border = B
                if 4 <= j <= 12:
                    c.number_format = "0.00"
            ws.cell(k, 7, f"=D{k}*F{k}").number_format = "0.00"
            ws.cell(k, 12, f"=G{k}-H{k}-I{k}-J{k}-K{k}").number_format = "0.00"
        last = r0 + len(rr)
        rt = last + 1
        ws.cell(rt, 1, "الإجمالي").font = Font(bold=True)
        for j, L in ((4, "D"), (5, "E"), (7, "G"), (8, "H"), (9, "I"), (10, "J"), (11, "K"), (12, "L")):
            c = ws.cell(rt, j, f"=SUM({L}{r0 + 1}:{L}{last})")
            c.number_format = "0.00"
            c.font = Font(bold=True)
        for j in range(1, 16):
            ws.cell(rt, j).fill = totf
            ws.cell(rt, j).border = B
        for j, w in enumerate([8, 20, 12, 10, 10, 10, 12, 11, 11, 13, 11, 11, 34, 34, 10], 1):
            ws.column_dimensions[chr(64 + j)].width = w
        ws.freeze_panes = ws.cell(r0 + 1, 2)
        return r0, last, rt

    ints = [r for r in rows if r["group"] != "external"]
    exts = [r for r in rows if r["group"] == "external"]
    sill = meta["sill"]
    ws1 = wb.active
    ws1.title = "محارة داخلية"
    note1 = (f"ارتفاع المحارة = صافي الارتفاع تحت البلاطة عند الغرفة (3.20 − عمق البلاطة/الكمرة) − 10 سم أسفل للمكاتب والغرف والسلالم، "
             f"و− 10 سم أسفل − 40 سم أعلى (سقف معلق) للطرقة وبهو المصعد؛ الحمامات وبئر المصعد والدكتات بلا محارة داخلية؛ لا محارة أسقف. "
             f"الخصم = جزء الفتحة الواقع داخل شريط المحارة: الباب 2.30 (يبدأ الشريط من 0.10 ⇒ 2.20 م)، "
             + (f"الشباك من الجلسة {sill:.2f} إلى البلاطة، " if sill else "الشباك بالارتفاع كله، ")
             + "شباك الخدمة 0.80×0.60، فتحة المصعد وأبواب الزجاج 2.30؛ الزجاج بالارتفاع الكامل غير محسوب في الطول. "
             "طول الوجه = طول الحائط/العمود الملاصق للغرفة شاملًا عرض الفتحات.")
    a0, a1, at = sheet(ws1, f"حصر محارة الدور {n} (منسوب {d['level']:+.2f}) — الأوجه الداخلية برقمها على الصورة F{n:02d}_plaster.png",
                       note1, ints, True)
    ws2 = wb.create_sheet("محارة الواجهات")
    note2 = (f"الواجهة: محارة بارتفاع الدور كامل {P['facade_height_used']:.2f} م (شاملة جبهة البلاطة) مقاسة على خط الوجه الداخلي "
             f"لحوائط الواجهة؛ خصم الشبابيك " + (f"من الجلسة {sill:.2f} إلى أعلى المباني ({sill + P['window_height_used']:.2f})" if sill else "بارتفاع المباني")
             + "، الأبواب 2.30، شبابيك الخدمة 0.80×0.60؛ الحائط الستائري والزجاج المنحني غير محسوب. "
             "الطول مقاس على الخط الداخلي لحائط الواجهة (عند الأركان الخارجية يزيد الوجه الخارجي بسمك الحائط — غير مضاف). "
             "عمود \"المكان\" = الغرفة التي خلف الوجه.")
    b0, b1, bt = sheet(ws2, f"حصر محارة واجهات الدور {n} — الأوجه E1.. على الصورة", note2, exts, False)

    s3 = wb.create_sheet("ملخص")
    s3.sheet_view.rightToLeft = True
    s3["A1"] = f"ملخص حصر محارة الدور {n}"
    s3["A1"].font = Font(bold=True, size=13)
    nsd = len(meta["shaft_doors"])
    nded = sum(1 for x in meta["shaft_doors"] if x["face"])
    s3["A2"] = (f"الدور {n} — عدد فتحات الدكت (باب خدمة 60×80): {nsd} فتحة؛ المخصوم منها من المحارة {nded} "
                f"({nded * 0.48:.2f} م²)" + (f"، و{nsd - nded} تطل على حمام بلا محارة فلم تُخصم" if nsd - nded else ""))
    s3["A2"].font = Font(bold=True, size=12, color="C00000")
    row = 4
    for j, h in enumerate(["البند", "عدد الأوجه", "طول الأوجه (م)", "الإجمالي (م²)", "الخصومات (م²)", "الصافي (م²)"], 1):
        c = s3.cell(row, j, h)
        c.font = Font(bold=True)
        c.fill = hdr
        c.border = B
    row += 1
    sh1, sh2 = ws1.title, ws2.title
    first_sum = row
    for key, lab in (("مكتب", "مكاتب"), ("غرفة خدمات", "غرف خدمات (IT / كهرباء / DAS ...)"), ("سلم", "سلالم (مفترض مثل الغرف)"),
                     ("طرقة", "الطرقة"), ("بهو المصعد", "بهو المصعد (مفترض مثل الطرقة)")):
        rng = lambda L: f"'{sh1}'!{L}{a0 + 1}:{L}{a1}"  # noqa: E731
        s3.cell(row, 1, lab)
        s3.cell(row, 2, f'=COUNTIF({rng("C")},"{key}")')
        s3.cell(row, 3, f'=SUMIF({rng("C")},"{key}",{rng("D")})')
        s3.cell(row, 4, f'=SUMIF({rng("C")},"{key}",{rng("G")})')
        s3.cell(row, 6, f'=SUMIF({rng("C")},"{key}",{rng("L")})')
        s3.cell(row, 5, f"=D{row}-F{row}")
        row += 1
    s3.cell(row, 1, "إجمالي المحارة الداخلية").font = Font(bold=True)
    for j, L in ((2, "B"), (3, "C"), (4, "D"), (5, "E"), (6, "F")):
        s3.cell(row, j, f"=SUM({L}{first_sum}:{L}{row - 1})").font = Font(bold=True)
    r_int = row
    row += 1
    s3.cell(row, 1, "المحارة الخارجية (الواجهات)").font = Font(bold=True)
    s3.cell(row, 2, f"=COUNTA('{sh2}'!A{b0 + 1}:A{b1})")
    s3.cell(row, 3, f"='{sh2}'!D{bt}")
    s3.cell(row, 4, f"='{sh2}'!G{bt}")
    s3.cell(row, 6, f"='{sh2}'!L{bt}")
    s3.cell(row, 5, f"=D{row}-F{row}")
    r_ext = row
    row += 1
    s3.cell(row, 1, "إجمالي محارة الدور").font = Font(bold=True)
    for j, L in ((2, "B"), (3, "C"), (4, "D"), (5, "E"), (6, "F")):
        s3.cell(row, j, f"={L}{r_int}+{L}{r_ext}").font = Font(bold=True)
    for rr_ in range(first_sum, row + 1):
        for j in range(1, 7):
            c = s3.cell(rr_, j)
            c.border = B
            if j >= 3:
                c.number_format = "0.00"
            if rr_ in (r_int, r_ext, row):
                c.fill = totf
    row += 2
    # per room
    s3.cell(row, 1, "حسب الغرفة").font = Font(bold=True)
    row += 1
    for j, h in enumerate(["الغرفة", "رقم الغرفة", "ارتفاع المحارة (م)", "عدد الأوجه", "الصافي (م²)"], 1):
        c = s3.cell(row, j, h)
        c.font = Font(bold=True)
        c.fill = hdr
        c.border = B
    row += 1
    seen = []
    for r in ints:
        if r["room_id"] not in seen:
            seen.append(r["room_id"])
    for rid in sorted(seen, key=lambda q: int(q.split("R")[-1])):
        ri = meta["rooms"][rid]
        rng = lambda L: f"'{sh1}'!{L}{a0 + 1}:{L}{a1}"  # noqa: E731
        vals = [ri["name"], rid, round(ri["band"][1] - ri["band"][0], 3), f'=COUNTIF({rng("O")},"{rid}")',
                f'=SUMIF({rng("O")},"{rid}",{rng("L")})']
        for j, v in enumerate(vals, 1):
            c = s3.cell(row, j, v)
            c.border = B
            if j in (3, 5):
                c.number_format = "0.00"
        row += 1
    row += 1
    s3.cell(row, 1, "غير محسوب في المحارة (للعلم)").font = Font(bold=True)
    row += 1
    np_ = meta["not_plastered_m"]
    items = [("أوجه الحمامات من الداخل (لا محارة — قرار المالك)", np_.get("wc", 0.0)),
             ("بئر المصعد من الداخل (افتراض: بلا محارة)", np_.get("lift", 0.0)),
             ("الدكتات من الداخل (افتراض: بلا محارة)", np_.get("shaft", 0.0)),
             ("زجاج بالارتفاع الكامل / حائط ستائري داخل الغرف", np_.get("room:glass", 0.0) + np_.get("corridor:glass", 0.0)),
             ("خط وهمي بين الطرقة وبهو المصعد (بلا حائط)", np_.get("corridor:none", 0.0) + np_.get("room:none", 0.0)),
             ("وجه حائط واجهة المصعد من البهو (مباني لاحقًا)", np_.get("corridor:liftfront", 0.0)),
             ("حائط ستائري / زجاج منحني على الواجهة", np_.get("external:glass", 0.0)),
             ("خط واجهة بلا حائط (حافة بلاطة/غير محدد)", np_.get("external:none", 0.0))]
    for lab, v in items:
        s3.cell(row, 1, lab)
        c = s3.cell(row, 3, round(v, 2))
        c.number_format = "0.00"
        s3.cell(row, 4, "م ط")
        row += 1
    for s in meta["shaft_doors"]:
        if not s["face"]:
            s3.cell(row, 1, f"دكت {s['shaft']}: {s['note']}")
            row += 1
    row += 1
    s3.cell(row, 1, "افتراضات تحتاج تأكيد المالك").font = Font(bold=True)
    row += 1
    for t in ("بهو المصعد محسوب مثل الطرقة (−10 أسفل −40 أعلى: سقف معلق).",
              "السلالم محسوبة مثل الغرف (−10 سم أسفل، حتى البلاطة).",
              "بئر المصعد والدكتات بلا محارة من الداخل.",
              "ارتفاع المحارة في كل غرفة = صافي الارتفاع تحت البلاطة في منتصف الغرفة (لا يتبع الكمرات فوق الحوائط).",
              "منطقة \"Waiting For The Update\" محسوبة كما هي مرسومة (قرار المالك)؛ التراسات وأحواض الزرع ودرواتها خارج الحصر.",
              "أوجه الحوائط المطلة على التراسات وأحواض الزرع محسوبة واجهة خارجية.",
              "الأعمدة وحوائط القص المرسومة في الإنشائي (كل الطبقات: Etabs-col و try و col-g) موجودة بالموقع: مقطوعة من الغرف "
              "وأوجهها محسوبة محارة (عمود \"منه خرسانة\")؛ شباك/باب مرسوم مكان عمود إنشائي لا يُخصم. الدعامات بين الشبابيك مباني."):
        s3.cell(row, 1, "• " + t)
        row += 1
    row += 1
    rp = meta["read_plan_prelim"]
    s3.cell(row, 1, "مقارنة مع التقدير المجمع في read_plan (summary.xlsx)").font = Font(bold=True)
    row += 1
    for lab, v in (("المحارة الداخلية — التقدير المجمع (بعد خصم كل الدكتات)", rp.get("internal_total_m2")),
                   ("الواجهات — التقدير المجمع", rp.get("external_m2"))):
        s3.cell(row, 1, lab)
        c = s3.cell(row, 6, v)
        c.number_format = "0.00"
        row += 1
    s3.cell(row, 1, "الفرق الداخلي: هنا يُخصم من الباب الجزء داخل شريط المحارة فقط (2.20 م)، والشباك من الجلسة إلى البلاطة؛ "
                    "والدكت المطل على حمام لا يُخصم.")
    row += 1
    s3.cell(row, 1, "الفرق في الواجهات: التقدير المجمع قاس خط حدود الدور شاملًا دروات أحواض الزرع (خارج الحصر)؛ "
                    "هنا يُقاس وجه حائط الواجهة الفعلي خلف أحواض الزرع والتراسات.")
    s3.column_dimensions["A"].width = 60
    for L in "BCDEF":
        s3.column_dimensions[L].width = 14
    wb.save(out_xlsx)


def run(n):
    d, rows, meta, rr = build(n)
    OUT.mkdir(parents=True, exist_ok=True)
    png, xlsx = OUT / f"F{n:02d}_plaster.png", OUT / f"F{n:02d}_plaster.xlsx"
    image(n, d, rows, meta, rr, png)
    workbook(n, d, rows, meta, xlsx)
    keep = ("no", "room_id", "room", "place", "group", "length", "conc_len", "height", "gross", "ded_door", "ded_window",
            "ded_other", "ded_shaft_door", "net", "openings", "note", "x1", "y1", "x2", "y2")
    ti = round(sum(r["net"] for r in rows if r["group"] != "external"), 2)
    te = round(sum(r["net"] for r in rows if r["group"] == "external"), 2)
    js = {"floor": d["floor"], "internal_net_m2": ti, "external_net_m2": te, "total_m2": round(ti + te, 2),
          "faces": [{k: r[k] for k in keep} for r in rows],
          "meta": {k: v for k, v in meta.items() if k != "params" and not k.startswith("_")}}
    (OUT / f"F{n:02d}_plaster.json").write_text(json.dumps(js, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        summary_card(n)
    except Exception as e:  # no browser: the Excel / plan are still written
        print("summary image not written:", e)
    print(f"F{n:02d}: {sum(1 for r in rows if r['group'] != 'external')} internal faces {ti} m2, "
          f"{sum(1 for r in rows if r['group'] == 'external')} facade faces {te} m2 -> {png.name}, {xlsx.name}")
    return png, xlsx


def summary_card(n, out_png=None):
    """One-page Arabic summary image of the plaster takeoff (for the contractor): gross, door / window / other / duct-door
    deductions and net per space type, interior + facades.  Reads output/takeoff/Fnn_plaster.json; rendered with
    the pre-installed Chromium (Playwright) so the Arabic text is shaped correctly."""
    js = json.loads((OUT / f"F{n:02d}_plaster.json").read_text(encoding="utf-8"))
    F = js["faces"]
    groups = [("مكاتب", lambda f: f["place"] == "مكتب"), ("غرف خدمات", lambda f: f["place"] == "غرفة خدمات"),
              ("سلالم", lambda f: f["place"] == "سلم"), ("الطرقة", lambda f: f["place"] == "طرقة"),
              ("بهو المصعد", lambda f: f["place"] == "بهو المصعد")]
    keys = ("gross", "ded_door", "ded_window", "ded_other", "ded_shaft_door", "net")

    def tot(sel):
        return {k: sum(f[k] for f in sel) for k in keys} | {"n": len(sel)}
    rows = [(lab, tot([f for f in F if fn(f)])) for lab, fn in groups]
    rows = [r for r in rows if r[1]["n"]]
    t_int = tot([f for f in F if f["group"] != "external"])
    t_ext = tot([f for f in F if f["group"] == "external"])
    t_all = {k: t_int[k] + t_ext[k] for k in keys} | {"n": t_int["n"] + t_ext["n"]}
    sd = js["meta"]["shaft_doors"]
    nded = sum(1 for x in sd if x["face"])
    fmt = lambda v: f"{v:,.2f}"  # noqa: E731

    def tr(lab, t, cls=""):
        return (f"<tr class='{cls}'><td class='l'>{lab}</td><td>{t['n']}</td>" +
                "".join(f"<td>{fmt(t[k])}</td>" for k in keys[:-1]) + f"<td class='net'>{fmt(t['net'])}</td></tr>")
    body = "".join(tr(l, t) for l, t in rows) + tr("إجمالي المحارة الداخلية", t_int, "sub") + \
        tr("محارة الواجهات الخارجية", t_ext, "sub") + tr("إجمالي محارة الدور", t_all, "tot")
    p = js["meta"].get("sill") or 0
    html = f"""<!doctype html><html dir="rtl" lang="ar"><head><meta charset="utf-8"><style>
body{{font-family:'DejaVu Sans',sans-serif;margin:0;padding:28px 34px;background:#fff;color:#1d2733;width:1180px}}
h1{{font-size:28px;margin:0 0 4px}} .sub1{{color:#555;font-size:15px;margin-bottom:18px}}
.cards{{display:flex;gap:14px;margin-bottom:18px}} .card{{flex:1;border:1px solid #d5dce4;border-radius:10px;padding:12px 16px}}
.card b{{display:block;font-size:26px;margin-top:4px}} .card.main{{background:#1f4e79;color:#fff;border-color:#1f4e79}}
table{{border-collapse:collapse;width:100%;font-size:16px}} th{{background:#1f4e79;color:#fff;padding:9px 6px;border:1px solid #1f4e79;font-size:14.5px}}
td{{padding:8px 6px;border:1px solid #d5dce4;text-align:center;direction:ltr}} td.l{{text-align:right;direction:rtl;font-weight:bold;background:#f4f7fb}}
td.net{{font-weight:bold;background:#f3f8ee}} tr.sub td{{background:#e3ecf7;font-weight:bold}} tr.tot td{{background:#1f4e79;color:#fff;font-weight:bold;font-size:17px}}
ul{{font-size:14px;color:#333;margin:16px 0 0;padding-right:20px;line-height:1.7}}
</style></head><body>
<h1>حصر المحارة — الدور {n} (منسوب {js['meta']['level']:+.2f})</h1>
<div class="sub1">مول ديوان — الكميات بالمتر المربع؛ التفاصيل وجهًا بوجه في F{n:02d}_plaster.xlsx والصورة المرقمة F{n:02d}_plaster.png</div>
<div class="cards">
<div class="card">المحارة الداخلية (صافي)<b>{fmt(t_int['net'])} م²</b></div>
<div class="card">محارة الواجهات (صافي)<b>{fmt(t_ext['net'])} م²</b></div>
<div class="card">فتحات الدكت (باب 60×80)<b>{len(sd)} فتحة</b></div>
<div class="card main">الكمية النهائية للدور<b>{fmt(t_all['net'])} م²</b></div></div>
<table><tr><th>البند</th><th>عدد الأوجه</th><th>الكمية الإجمالية م²</th><th>خصم الأبواب م²</th><th>خصم الشبابيك م²</th>
<th>خصم فتحات المصعد وأبواب الزجاج م²</th><th>خصم أبواب الدكت م²</th><th>الكمية الصافية م²</th></tr>{body}</table>
<ul>
<li>ارتفاع المحارة = صافي الارتفاع تحت البلاطة − 10 سم من أسفل (مكاتب وغرف وسلالم)، و− 50 سم في الطرقة وبهو المصعد (سقف معلق).</li>
<li>الحمامات بدون محارة داخلية، ولا توجد محارة أسقف؛ الحائط الستائري والزجاج بالارتفاع الكامل غير محسوب.</li>
<li>الأبواب بارتفاع 2.30؛ {"الشبابيك بجلسة %.2f م" % p if p else "الشبابيك بالارتفاع الكامل"}؛ شبابيك الخدمة 0.80×0.60؛ الواجهات بارتفاع الدور 3.20.</li>
<li>الأعمدة وحوائط القص المرسومة في الإنشائي محسوبة بأوجهها (منها {sum(f['conc_len'] for f in F):,.1f} م ط أوجه خرسانة)، ولا يُخصم شباك أو باب مرسوم مكان عمود إنشائي.</li>
<li>باب خدمة 60×80 لكل دكت: {len(sd)} فتحة، المخصوم منها {nded} ({nded * 0.48:.2f} م²).</li>
</ul></body></html>"""
    out_png = out_png or OUT / f"F{n:02d}_plaster_summary.png"
    import os
    import shutil
    import subprocess
    import tempfile
    exe = os.environ.get("CHROME") or next((c for c in ("/opt/pw-browsers/chromium", shutil.which("chromium"),
                                                          shutil.which("google-chrome"), shutil.which("chrome"),
                                                          r"C:\Program Files\Google\Chrome\Application\chrome.exe")
                                            if c and Path(c).exists()), None)
    if exe is None:
        raise RuntimeError("no Chrome/Chromium found (set CHROME=path)")
    with tempfile.TemporaryDirectory() as td:
        h = Path(td) / "card.html"
        h.write_text(html, encoding="utf-8")
        subprocess.run([exe, "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=2", f"--screenshot={out_png}", "--window-size=1250,770",
                        h.as_uri()], check=True, capture_output=True, timeout=120)
    return out_png


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("floors", nargs="+", type=int)
    a = ap.parse_args(argv)
    for n in a.floors:
        run(n)


if __name__ == "__main__":
    main()
