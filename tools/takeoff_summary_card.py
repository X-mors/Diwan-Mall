"""
One-page summary image of a floor's masonry takeoff, to send to the contractor (owner 2026-11-30:
"صورة ملخص بالحصر مكتوب فيها الكميات و خصم الابواب و الشبابيك و الكمية النهائية").

Reads output/plan/Fnn.json (read_plan.py) and uses the same wall rows as takeoff_sheet.py, so the numbers match
Fnn_masonry.xlsx exactly. Writes output/takeoff/Fnn_masonry_summary.png (and the .html it is rendered from).

    python tools/takeoff_summary_card.py 10
    python tools/takeoff_summary_card.py 8 9 10

Rendering: the HTML is rendered by headless Chromium through Node Playwright (`require('playwright')`), which
shapes Arabic correctly. Font: Cairo from Google Fonts when reachable, else the system sans font.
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

PLAN = OUT_DIR / "plan"
OUT = OUT_DIR / "takeoff"
T_AR = {"0.10": "10 سم", "0.12": "12 سم", "0.15": "15 سم", "0.20": "20 سم", "0.25": "25 سم", "0.30": "30 سم",
        "0.40": "40 سم", "0.50": "50 سم", "0.60": "60 سم", "other": "قطع بسمك غير قياسي"}


def _f(x, nd=2):
    return f"{x:,.{nd}f}"


def data(n):
    d = json.loads((PLAN / f"F{n:02d}.json").read_text(encoding="utf-8"))
    pre = d["preliminary"]
    rows = pre["masonry_walls"]
    by = defaultdict(lambda: Counter())
    for r in rows:
        k = r["family"]
        c = by[k]
        c["n"] += 1
        for f in ("length_gross", "area_gross", "ded_door", "ded_window", "ded_opening", "ded_concrete",
                  "ded_shaft_door", "area_net"):
            c[f] += r.get(f) or 0.0
    tot = Counter()
    for c in by.values():
        tot.update(c)
    ref = pre["masonry"]["ALL|ALL"]["area_net"]
    if abs(tot["area_net"] - ref) > 0.05:
        raise SystemExit(f"F{n:02d}: per-wall total {tot['area_net']:.2f} != floor total {ref}")
    doors, svc, wins = Counter(), Counter(), Counter()
    for r in rows:
        for o in r.get("openings") or []:
            w = round(o["width"], 2)
            if o["type"] == "door":
                doors[w] += 1
            elif o["type"] == "window" and abs(w - 0.80) <= 0.03:
                svc[w] += 1
            elif o["type"] == "window":
                wins[w] += 1
            else:
                doors[w] += 1
    n_duct = sum(len(v) for v in (pre.get("shaft_doors", {}).get("by_wall") or {}).values())
    hts = (pre.get("masonry_heights") or {}).get("length_by_height") or {}
    return d, by, tot, doors, svc, wins, n_duct, hts


def build_html(n):
    d, by, tot, doors, svc, wins, n_duct, hts = data(n)
    sill = d["params"].get("window_sill")
    keys = sorted(by, key=lambda k: (k == "other", k))
    trs = []
    for k in keys:
        c = by[k]
        trs.append(
            f"<tr><td class='l'>مباني {T_AR.get(k, k)}</td><td>{c['n']}</td><td>{_f(c['length_gross'])}</td>"
            f"<td>{_f(c['area_gross'])}</td><td>{_f(c['ded_door'])}</td><td>{_f(c['ded_window'] + c['ded_opening'])}</td>"
            f"<td>{_f(c['ded_shaft_door'])}</td><td>{_f(c['ded_concrete'])}</td><td class='net'>{_f(c['area_net'])}</td></tr>")
    trs.append(
        f"<tr class='tot'><td class='l'>الإجمالي</td><td>{tot['n']}</td><td>{_f(tot['length_gross'])}</td>"
        f"<td>{_f(tot['area_gross'])}</td><td>{_f(tot['ded_door'])}</td><td>{_f(tot['ded_window'] + tot['ded_opening'])}</td>"
        f"<td>{_f(tot['ded_shaft_door'])}</td><td>{_f(tot['ded_concrete'])}</td><td class='net'>{_f(tot['area_net'])}</td></tr>")
    ded_all = tot["ded_door"] + tot["ded_window"] + tot["ded_opening"] + tot["ded_shaft_door"] + tot["ded_concrete"]

    op = []
    for w, k in sorted(doors.items()):
        op.append((f"باب {w:.2f}", k, f"{w + 0.05:.2f} × 2.30", k * (w + 0.05) * 2.30))
    op_d = sum(doors.values())
    for w, k in sorted(svc.items()):
        op.append((f"شباك خدمات {w:.2f} × 0.60", k, "0.85 × 0.65", k * 0.85 * 0.65))
    for w, k in sorted(wins.items()):
        op.append((f"شباك {w:.2f}", k, f"{w:.2f} × " + ("الارتفاع فوق جلسة 1.00" if sill else "ارتفاع الحائط كله"), None))
    op.append(("باب خدمة دكت (غير مرسوم)", n_duct, "0.60 × 0.80", n_duct * 0.48))
    op_rows = "".join(f"<tr><td class='l'>{html.escape(a)}</td><td>{b}</td><td>{html.escape(c)}</td></tr>" for a, b, c, _ in op)

    h_rows = "".join(f"<tr><td>{k}</td><td>{_f(v)}</td></tr>" for k, v in sorted(hts.items(), reverse=True))
    level = d.get("level")
    notes = [
        "الارتفاع = 3.20 من وش بلاطة لوش بلاطة ناقص عمق الخرسانة فوق الحائط (بلاطة 20 ← 3.00، بلاطة 35 ← 2.85، كمرة 70 ← 2.50، كمرة 90 ← 2.30).",
        "الأبواب بارتفاع 2.30 وعرض الفتحة في المباني = عرض الباب + 5 سم. شبابيك الخدمات 80×60 فتحتها 85×65.",
        ("باقي الشبابيك بجلسة 1.00 مباني تحت الشباك." if sill else "باقي الشبابيك فراغ بارتفاع الحائط كله (لا مباني تحتها)."),
        "باب خدمة 60×80 لكل دكت يُخصم من الحائط المحيط بالدكت.",
        "خصم الخرسانة = أجزاء الحوائط الواقعة داخل أعمدة وحوائط القص بالإنشائي.",
        "غير داخل في الحصر: الزرّاعات والدراوي، حائط واجهة المصعد تحت الكمرة (مباني لاحقًا)، الحوائط على عناصر خرسانية.",
        "التفصيل لكل حائط برقمه في ملف الإكسل والصورة المرقمة لنفس الدور.",
    ]
    notes_html = "".join(f"<li>{html.escape(t)}</li>" for t in notes)
    lvl = f" (منسوب {level:+.2f})" if isinstance(level, (int, float)) else ""
    return f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#fff;font-family:'Cairo','DejaVu Sans',sans-serif;color:#1d2733;}}
.page{{width:1240px;padding:40px 48px;}}
.hd{{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:4px solid #1f4e79;padding-bottom:12px;margin-bottom:22px}}
h1{{margin:0;font-size:34px;color:#1f4e79;font-weight:800}}
.sub{{font-size:18px;color:#555}}
.kpis{{display:flex;gap:16px;margin-bottom:24px}}
.k{{flex:1;border:1px solid #d5dde6;border-radius:10px;padding:14px 18px;background:#f6f9fc}}
.k .t{{font-size:15px;color:#555}} .k .v{{font-size:30px;font-weight:800}} .k .u{{font-size:15px;color:#777;margin-right:4px}}
.k.minus .v{{color:#b03a2e}} .k.net{{background:#1f4e79;border-color:#1f4e79;color:#fff}} .k.net .t,.k.net .u{{color:#dbe7f3}}
h2{{font-size:21px;margin:22px 0 8px;color:#1f4e79}}
table{{width:100%;border-collapse:collapse;font-size:17px}}
th{{background:#1f4e79;color:#fff;font-weight:600;padding:8px 6px;border:1px solid #1f4e79}}
td{{padding:7px 6px;border:1px solid #d5dde6;text-align:center;font-variant-numeric:tabular-nums}}
td.l{{text-align:right;font-weight:600}} td.net{{font-weight:800;color:#1f4e79}}
tr.tot td{{background:#fff2cc;font-weight:800}}
.two{{display:flex;gap:24px}} .two>div{{flex:1}}
ul{{margin:6px 0 0;padding-right:22px;font-size:16px;line-height:1.75}}
.ft{{margin-top:18px;font-size:14px;color:#777;border-top:1px solid #d5dde6;padding-top:8px}}
</style></head><body><div class="page">
<div class="hd"><div><h1>ملخص حصر المباني — الدور {n}</h1><div class="sub">مول ديوان{lvl} — الكميات بالمتر المسطح (م²)</div></div>
<div class="sub">عدد الحوائط المحسوبة: {tot['n']}</div></div>
<div class="kpis">
<div class="k"><div class="t">المساحة الإجمالية</div><div class="v">{_f(tot['area_gross'])}<span class="u">م²</span></div></div>
<div class="k minus"><div class="t">خصم الأبواب</div><div class="v">− {_f(tot['ded_door'])}<span class="u">م²</span></div></div>
<div class="k minus"><div class="t">خصم الشبابيك</div><div class="v">− {_f(tot['ded_window'] + tot['ded_opening'])}<span class="u">م²</span></div></div>
<div class="k minus"><div class="t">خصم أبواب الدكت والخرسانة</div><div class="v">− {_f(tot['ded_shaft_door'] + tot['ded_concrete'])}<span class="u">م²</span></div></div>
<div class="k net"><div class="t">الكمية النهائية الصافية</div><div class="v">{_f(tot['area_net'])}<span class="u">م²</span></div></div>
</div>
<h2>الكميات حسب سمك الحائط</h2>
<table><tr><th>البند</th><th>عدد الحوائط</th><th>الطول (م)</th><th>المساحة الإجمالية (م²)</th><th>خصم الأبواب (م²)</th>
<th>خصم الشبابيك (م²)</th><th>خصم أبواب الدكت (م²)</th><th>خصم الخرسانة (م²)</th><th>الصافي (م²)</th></tr>{''.join(trs)}</table>
<div class="sub" style="margin-top:6px">إجمالي الخصومات = <span dir='ltr'>{_f(tot['area_gross'])} − {_f(tot['area_net'])} = {_f(ded_all)}</span> م²</div>
<div class="two">
<div><h2>الفتحات المخصومة (عدد {op_d} باب، {sum(svc.values()) + sum(wins.values())} شباك، {n_duct} دكت)</h2>
<table><tr><th>الفتحة</th><th>العدد</th><th>مقاس الفتحة في المباني (م)</th></tr>{op_rows}</table></div>
<div style="flex:.6"><h2>أطوال الحوائط حسب الارتفاع</h2>
<table><tr><th>ارتفاع المباني (م)</th><th>الطول (م)</th></tr>{h_rows}</table></div>
</div>
<h2>أسس الحصر</h2><ul>{notes_html}</ul>
<div class="ft">المصدر: اللوحة المعمارية للدور {n} والسقف الإنشائي فوقه — ملف التفصيل F{n:02d}_masonry.xlsx</div>
</div></body></html>"""


RENDER_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [src, out] = process.argv.slice(1);
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1240, height: 800 }, deviceScaleFactor: 2 });
  await p.goto('file://' + src, { waitUntil: 'networkidle', timeout: 20000 }).catch(() => {});
  await p.evaluate(() => document.fonts.ready);
  await p.locator('.page').screenshot({ path: out });
  await b.close();
})();
"""


def run(n):
    OUT.mkdir(parents=True, exist_ok=True)
    h = OUT / f"F{n:02d}_masonry_summary.html"
    png = OUT / f"F{n:02d}_masonry_summary.png"
    h.write_text(build_html(n), encoding="utf-8")
    subprocess.run(["node", "-e", RENDER_JS, str(h.resolve()), str(png.resolve())], check=True)
    print(f"F{n:02d}: -> {png.name}")
    return png


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("floors", nargs="+", type=int)
    a = ap.parse_args(argv)
    for n in a.floors:
        run(n)


if __name__ == "__main__":
    main()
