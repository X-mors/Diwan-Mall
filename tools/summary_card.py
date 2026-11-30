"""
One-page Arabic summary of a floor's masonry takeoff, as an image to send to the contractor (owner 2026-11-30):
gross quantities, door / window / concrete / duct-door deductions and the final net quantity, by wall thickness,
plus the opening counts and the basis of measurement.

    python tools/summary_card.py 9        # -> output/takeoff/F09_summary.html + F09_summary.png

Reads output/plan/Fnn.json (read_plan.py) through takeoff_sheet's ordering, so the numbers equal Fnn_masonry.xlsx.
The PNG is rendered with Chromium (node + playwright, pre-installed in the cloud); without it only the HTML is written.
"""
import argparse
import html
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from diwan_common import OUT_DIR  # noqa: E402
import takeoff_sheet as ts  # noqa: E402

OUT = OUT_DIR / "takeoff"
FLOOR_AR = {2: "الثاني", 3: "الثالث", 4: "الرابع", 5: "الخامس", 6: "السادس", 7: "السابع", 8: "الثامن", 9: "التاسع",
            10: "العاشر", 11: "الحادي عشر"}
GROUPS = [("0.10", "حوائط 10 سم"), ("0.12", "حوائط 12 سم"), ("0.25", "حوائط 25 سم (واجهات وحول السلالم)"),
          ("0.30", "حوائط 30 سم (منها ضلع المصعد C)")]


def f2(v):
    return f"{v:,.2f}"


def build(n):
    d = ts._load(n)
    pre = d["preliminary"]
    rows = ts._order([dict(r) for r in pre["masonry_walls"]])
    g = defaultdict(lambda: defaultdict(float))
    for r in rows:
        fam = r["family"] if r["family"] in dict(GROUPS) else "other"
        x = g[fam]
        x["n"] += 1
        x["L"] += r["length_gross"]
        x["gross"] += r["length_gross"] * r["height"]
        x["door"] += r["ded_door"]
        x["win"] += r["ded_window"] + r["ded_opening"]
        x["conc"] += r["ded_concrete"]
        x["duct"] += r.get("ded_shaft_door", 0.0)
        x["net"] += r["area_net"]
    labels = dict(GROUPS)
    labels["other"] = "قطع وصلات قصيرة بسمك غير قياسي (عند الأعمدة)"
    order = [k for k, _ in GROUPS if k in g] + (["other"] if "other" in g else [])
    tot = defaultdict(float)
    trs = []
    for k in order:
        x = g[k]
        for c in ("n", "L", "gross", "door", "win", "conc", "duct", "net"):
            tot[c] += x[c]
        trs.append(f"<tr><td class='l'>{labels[k]}</td><td>{int(x['n'])}</td><td>{f2(x['L'])}</td><td>{f2(x['gross'])}</td>"
                   f"<td>{f2(x['door'])}</td><td>{f2(x['win'])}</td><td>{f2(x['conc'])}</td><td>{f2(x['duct'])}</td>"
                   f"<td class='net'>{f2(x['net'])}</td></tr>")
    ded_all = tot["door"] + tot["win"] + tot["conc"] + tot["duct"]
    trs.append(f"<tr class='tot'><td class='l'>الإجمالي</td><td>{int(tot['n'])}</td><td>{f2(tot['L'])}</td><td>{f2(tot['gross'])}</td>"
               f"<td>{f2(tot['door'])}</td><td>{f2(tot['win'])}</td><td>{f2(tot['conc'])}</td><td>{f2(tot['duct'])}</td>"
               f"<td class='net'>{f2(tot['net'])}</td></tr>")
    ref = pre["masonry"]["ALL|ALL"]["area_net"]
    if abs(tot["net"] - ref) > 0.05:
        raise SystemExit(f"F{n:02d}: summary {tot['net']:.2f} != floor total {ref}")
    # openings
    doors, svc, wins = Counter(), Counter(), Counter()
    for r in rows:
        for o in r.get("openings") or []:
            w = round(o["width"], 2)
            if o["type"] == "window":
                (svc if abs(w - 0.80) <= 0.03 else wins)[w] += 1
            else:
                doors[w] += 1
    n_duct = sum(len(v) for v in (pre.get("shaft_doors", {}).get("by_wall") or {}).values())
    sill = d["params"].get("window_sill")
    op = []
    for w, k in sorted(doors.items()):
        op.append(f"<tr><td class='l'>باب عرض {w:.2f}</td><td>{k}</td><td class='dim'>{w + 0.05:.2f} × 2.30</td></tr>")
    op.append(f"<tr class='sub'><td class='l'>إجمالي الأبواب</td><td>{sum(doors.values())}</td><td></td></tr>")
    for w, k in sorted(wins.items(), reverse=True):
        op.append(f"<tr><td class='l'>شباك واجهة عرض {w:.2f}</td><td>{k}</td><td>{w:.2f} × "
                  + ("الارتفاع فوق جلسة 1.00" if sill else "الارتفاع كامل") + "</td></tr>")
    for w, k in sorted(svc.items()):
        op.append(f"<tr><td class='l'>شباك خدمات 0.80 × 0.60</td><td>{k}</td><td class='dim'>0.85 × 0.65</td></tr>")
    op.append(f"<tr class='sub'><td class='l'>إجمالي الشبابيك</td><td>{sum(wins.values()) + sum(svc.values())}</td><td></td></tr>")
    op.append(f"<tr class='sub'><td class='l'>فتحات أبواب الدكت (غير مرسومة)</td><td>{n_duct}</td><td class='dim'>0.60 × 0.80</td></tr>")
    mh = pre.get("masonry_heights", {}).get("length_by_height") or {}
    hl = "، ".join(f"{h} م ← {v:.1f} م طولي" for h, v in mh.items())
    lift = next((r for r in rows if r["id"] == "LIFT-C"), None)
    notes = [
        "ارتفاع المباني = 3.20 م (من وش بلاطة لوش بلاطة) ناقص عمق الخرسانة فوق الحائط حسب اللوحة الإنشائية: "
        "بلاطة 20 سم ← 3.00، بلاطة 35 سم ← 2.85، كمرة عمق 70 ← 2.50، كمرة عمق 90 ← 2.30.",
        f"توزيع الأطوال حسب الارتفاع: {hl}." if hl else "",
        "الأبواب: ارتفاع 2.30 م، وعرض الفتحة في المباني = عرض الباب + 5 سم.",
        ("الشبابيك: جلسة 1.00 م مباني تحت الشباك." if sill else
         "شبابيك الواجهة: الفتحة بالارتفاع الكامل (لا مباني تحت الشباك في هذا الدور). شبابيك الخدمات 80×60 ← فتحة 85×65."),
        "خصم الخرسانة: أجزاء الحوائط الواقعة داخل أعمدة وحوائط قص اللوحة الإنشائية.",
        "باب خدمة 60×80 لكل دكت يُخصم من الحائط المحيط بالدكت.",
        "غير محسوب: الحوائط الزجاجية (كيرتن وول)، حائط واجهة المصعد تحت الكمرة (يُبنى لاحقًا)، أحواض الزرع ودراويها.",
        (f"ضلع المصعد C ({lift['length_gross']:.2f} م × {lift['height']:.2f}) محسوب تحت كمرة 25×90 مفترضة." if lift else ""),
        "الأطوال مقاسة على محور الحائط. الكميات صافية بدون نسبة هالك.",
    ]
    notes_html = "".join(f"<li>{html.escape(t)}</li>" for t in notes if t)
    head = f"حصر أعمال المباني — الدور {FLOOR_AR.get(n, n)}"
    page = f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;800&display=swap" rel="stylesheet">
<style>
body{{margin:0;background:#fff;font-family:'Cairo','DejaVu Sans',sans-serif;color:#1d2433}}
.card{{width:1180px;padding:34px 40px 28px;box-sizing:border-box}}
h1{{margin:0;font-size:32px;font-weight:800}}
.sub0{{color:#5b6475;font-size:16px;margin:4px 0 20px}}
.kpis{{display:flex;gap:14px;margin-bottom:22px}}
.k{{flex:1;border:1px solid #dfe3ea;border-radius:10px;padding:12px 16px;background:#f7f9fc}}
.k .t{{font-size:14px;color:#5b6475}} .k .v{{font-size:26px;font-weight:800}}
.k.neg .v{{color:#b03a2e}} .k.fin{{background:#e8f5ee;border-color:#9fd3b5}} .k.fin .v{{color:#1e7b4a}}
h2{{font-size:19px;margin:18px 0 8px}}
table{{border-collapse:collapse;width:100%;font-size:16px}}
th{{background:#24324a;color:#fff;font-weight:600;padding:8px 6px;border:1px solid #24324a}}
td{{border:1px solid #dfe3ea;padding:7px 6px;text-align:center;font-variant-numeric:tabular-nums}}
td.l{{text-align:right;padding-right:10px}} td.dim{{direction:ltr}}
tr.tot td{{background:#fff4d6;font-weight:800}} td.net{{font-weight:700;color:#1e7b4a}}
tr.sub td{{background:#f1f4f8;font-weight:700}}
.two{{display:flex;gap:26px;align-items:flex-start}} .two>div{{flex:1}}
ul{{margin:0;padding-right:20px;font-size:14.5px;line-height:1.75}}
.foot{{margin-top:16px;color:#7a8394;font-size:13px}}
</style></head><body><div class="card">
<h1>{head}</h1>
<div class="sub0">منسوب <bdi dir='ltr'>{d['level']:+.2f}</bdi> — الوحدة: متر مربع (م²) — مرفق لوحة الحوائط المرقمة وشيت الإكسل بنفس الترقيم ({len(rows)} حائط)</div>
<div class="kpis">
<div class="k"><div class="t">المساحة الإجمالية</div><div class="v">{f2(tot['gross'])}</div></div>
<div class="k neg"><div class="t">خصم الأبواب</div><div class="v">− {f2(tot['door'])}</div></div>
<div class="k neg"><div class="t">خصم الشبابيك</div><div class="v">− {f2(tot['win'])}</div></div>
<div class="k neg"><div class="t">خصم خرسانة وأبواب دكت</div><div class="v">− {f2(tot['conc'] + tot['duct'])}</div></div>
<div class="k fin"><div class="t">الكمية الصافية</div><div class="v">{f2(tot['net'])} م²</div></div>
</div>
<h2>الكميات حسب سمك الحائط</h2>
<table><tr><th>البند</th><th>عدد الحوائط</th><th>الطول (م)</th><th>المساحة الإجمالية</th><th>خصم الأبواب</th>
<th>خصم الشبابيك</th><th>خصم الخرسانة</th><th>خصم أبواب الدكت</th><th>الصافي (م²)</th></tr>{''.join(trs)}</table>
<div class="two">
<div><h2>الفتحات المخصومة</h2><table><tr><th>البند</th><th>العدد</th><th>مقاس الفتحة في المباني (عرض × ارتفاع م)</th></tr>{''.join(op)}</table></div>
<div><h2>أسس الحصر</h2><ul>{notes_html}</ul></div>
</div>
<div class="foot">إجمالي الخصومات {f2(ded_all)} م² = أبواب {f2(tot['door'])} + شبابيك {f2(tot['win'])} + خرسانة {f2(tot['conc'])} + أبواب دكت {f2(tot['duct'])}</div>
</div></body></html>"""
    OUT.mkdir(parents=True, exist_ok=True)
    hp = OUT / f"F{n:02d}_summary.html"
    hp.write_text(page, encoding="utf-8")
    png = OUT / f"F{n:02d}_summary.png"
    js = ("const {chromium}=require('playwright');(async()=>{const b=await chromium.launch();"
          "const p=await b.newPage({viewport:{width:1180,height:800},deviceScaleFactor:2});"
          f"await p.goto('file://{hp.resolve()}');await p.waitForTimeout(1500);"
          f"const e=await p.$('.card');await e.screenshot({{path:'{png.resolve()}'}});await b.close();}})();")
    try:
        subprocess.run(["node", "-e", js], check=True, timeout=120)
    except Exception as e:
        print("PNG not rendered (needs node + playwright):", e)
    print(f"F{n:02d}: net {tot['net']:.2f} m2 -> {hp.name}, {png.name}")
    return png


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("floors", nargs="+", type=int)
    for n in ap.parse_args(argv).floors:
        build(n)


if __name__ == "__main__":
    main()
