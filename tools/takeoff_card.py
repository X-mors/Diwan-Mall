"""
One-page summary image of a floor's masonry takeoff, in Arabic, to send to the contractor (owner 2026-11-30):
gross quantity per wall thickness, door / window / concrete / duct-door deductions, and the final net quantity,
plus the opening counts.  Numbers come from output/plan/Fnn.json (read_plan.py) and the counts table of
output/takeoff/Fnn_masonry.xlsx (takeoff_sheet.py), so run those first.

    python tools/takeoff_card.py 8          # -> output/takeoff/F08_summary.png (+ .html)

Rendering: HTML screenshot with the pre-installed Chromium (node + playwright), so Arabic is shaped correctly.
"""
import html
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from diwan_common import OUT_DIR  # noqa: E402

OUT = OUT_DIR / "takeoff"
FAM_AR = {"other": "قطع بأسماك غير قياسية"}


def _f(v, nd=2):
    return f"{v:,.{nd}f}" if v else "—"


def _counts(n):
    """Rows of the 'عدد الفتحات' table in the takeoff Excel summary sheet."""
    import openpyxl
    p = OUT / f"F{n:02d}_masonry.xlsx"
    if not p.exists():
        return []
    ws = openpyxl.load_workbook(p, data_only=False)["ملخص"]
    rows, on = [], False
    for r in ws.iter_rows(values_only=True):
        if r[0] and str(r[0]).startswith("عدد الفتحات"):
            on = True
            continue
        if on:
            if r[0] is None:
                break
            if r[0] != "البند":
                rows.append((r[0], r[1], r[2]))
    return rows


def build(n):
    d = json.loads((OUT_DIR / "plan" / f"F{n:02d}.json").read_text(encoding="utf-8"))
    m = d["preliminary"]["masonry"]
    fams = sorted((k.split("|")[0] for k in m if k.endswith("|ALL") and not k.startswith("ALL")),
                  key=lambda f: (f == "other", f))
    head = ["سمك الحائط", "عدد الحوائط", "الطول (م)", "المساحة الإجمالية (م²)", "خصم الأبواب (م²)",
            "خصم الشبابيك (م²)", "خصم خرسانة الإنشائي (م²)", "خصم فتحات الدكت (م²)", "الصافي (م²)"]
    keys = ["n", "length_gross", "area_gross", "ded_door", "ded_window", "ded_concrete", "ded_shaft_door", "area_net"]

    def row(label, a, cls=""):
        cells = [f"<td class='lab'>{html.escape(label)}</td>"]
        for k in keys:
            v = a.get(k, 0)
            cells.append(f"<td>{v if k == 'n' else _f(v)}</td>")
        return f"<tr class='{cls}'>{''.join(cells)}</tr>"

    body = "".join(row(FAM_AR[f] if f in FAM_AR else f"{float(f) * 100:.0f} سم", m[f"{f}|ALL"]) for f in fams)
    tot = dict(m["ALL|ALL"])
    # net = sum of the per-wall rows (exactly the Excel total; the stored floor total is rounded once more)
    tot["area_net"] = round(sum(w["area_net"] for w in d["preliminary"]["masonry_walls"]), 2)
    body += row("الإجمالي", tot, "tot")
    ded = tot["ded_door"] + tot["ded_window"] + tot["ded_concrete"] + tot["ded_shaft_door"]
    cnt = "".join(f"<tr><td class='lab'>{html.escape(str(a))}</td><td>{b}</td><td>{html.escape(str(c or ''))}</td></tr>"
                  for a, b, c in _counts(n))
    lvl = d.get("level")
    notes = [
        "ارتفاع المباني = 3.20 − عمق الخرسانة فوق الحائط من اللوحة الإنشائية: بلاطة 20 ← 3.00، بلاطة 35 ← 2.85، كمرة 70 ← 2.50، كمرة 90 ← 2.30.",
        "الأبواب بارتفاع 2.30 وعرض الفتحة في المباني = عرض اللوحة + 5 سم.",
        "شبابيك الخدمات 80×60 (فتحة المباني 85×65)؛ باقي الشبابيك فراغ بالارتفاع الكامل." if n not in (2, 5) else
        "شبابيك الخدمات 80×60 (فتحة المباني 85×65)؛ باقي الشبابيك جلسة 1.00 مباني تحت الشباك.",
        "فتحة باب خدمة 60×80 لكل دكت تُخصم من الحائط المحيط به.",
        "يُخصم طول الحائط الواقع داخل أعمدة وحوائط القص والكور الخرساني حسب اللوحة الإنشائية.",
        "الضلع الطويل لحائط المصعد (حرف C) محسوب مباني بارتفاع 2.30 تحت كمرة 25×90 موجودة فوقه (أكدها المالك).",
        "خارج الحصر: الزرّاعات ودراويها وبروزات البلاطات الديكورية وحائط واجهة المصعد تحت الكمرة (مباني لاحقًا).",
    ]
    nt = "".join(f"<li>{html.escape(t)}</li>" for t in notes)
    page = f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><style>
body{{margin:0;background:#fff;font-family:'DejaVu Sans',sans-serif;color:#1d2433}}
.card{{width:1180px;padding:36px 44px}}
h1{{margin:0;font-size:30px}} .sub{{color:#5b6472;margin:6px 0 22px;font-size:16px}}
table{{border-collapse:collapse;width:100%;font-size:16px;margin-bottom:22px}}
th{{background:#1f4e79;color:#fff;padding:9px 6px;font-weight:bold;border:1px solid #1f4e79}}
td{{border:1px solid #c9d1dc;padding:7px 6px;text-align:center;font-variant-numeric:tabular-nums}}
td.lab{{text-align:right;font-weight:bold;background:#f4f7fb}}
tr.tot td{{background:#e3ecf7;font-weight:bold;border-top:2px solid #1f4e79}}
.row{{display:flex;gap:22px;align-items:stretch}}
.box{{flex:1;border:1px solid #c9d1dc;border-radius:8px;padding:14px 18px}}
.box h2{{font-size:18px;margin:0 0 10px;color:#1f4e79}}
.big{{background:#1f4e79;color:#fff;border-radius:10px;padding:18px 22px;text-align:center;min-width:300px}}
.big .v{{font-size:44px;font-weight:bold;margin:6px 0}} .big .l{{font-size:17px}}
.calc{{font-size:16px;line-height:1.9}} .calc b{{float:left}}
ul{{margin:0;padding-right:20px;font-size:14.5px;line-height:1.7;color:#333}}
.small table{{font-size:15px;margin:0}} .small td{{padding:4px 6px}}
</style></head><body><div class="card">
<h1>مول ديوان — حصر أعمال المباني — الدور {n}</h1>
<div class="sub">منسوب +{lvl:.2f} · عدد الحوائط المحسوبة {tot['n']} · التفصيل حائط بحائط في ملف الإكسيل F{n:02d}_masonry.xlsx وصورة الترقيم · {date.today():%Y-%m-%d}</div>
<table><tr>{''.join(f'<th>{html.escape(h)}</th>' for h in head)}</tr>{body}</table>
<div class="row">
 <div class="box calc"><h2>ملخص الحساب (م²)</h2>
  المساحة الإجمالية للحوائط <b>{_f(tot['area_gross'])}</b><br>
  − خصم الأبواب <b>{_f(tot['ded_door'])}</b><br>
  − خصم الشبابيك <b>{_f(tot['ded_window'])}</b><br>
  − خصم فتحات الدكت <b>{_f(tot['ded_shaft_door'])}</b><br>
  − خصم خرسانة الإنشائي داخل الحوائط <b>{_f(tot['ded_concrete'])}</b><br>
  إجمالي الخصومات <b>{_f(ded)}</b>
 </div>
 <div class="big"><div class="l">الكمية النهائية (صافي المباني)</div><div class="v">{_f(tot['area_net'])}</div><div class="l">متر مربع</div>
  <div class="l">الدور {n}</div></div>
</div>
<div class="row" style="margin-top:22px">
 <div class="box small"><h2>عدد الفتحات المخصومة</h2><table><tr><th>البند</th><th>العدد</th><th>المقاس في المباني</th></tr>{cnt}</table></div>
 <div class="box"><h2>أسس الحساب</h2><ul>{nt}</ul></div>
</div></div></body></html>"""
    out_html = OUT / f"F{n:02d}_summary.html"
    out_png = OUT / f"F{n:02d}_summary.png"
    out_html.write_text(page, encoding="utf-8")
    js = ("const {chromium}=require('playwright');(async()=>{const b=await chromium.launch();"
          "const p=await b.newPage({viewport:{width:1270,height:800},deviceScaleFactor:2});"
          f"await p.goto('file://{out_html.resolve()}');"
          f"await p.locator('.card').screenshot({{path:'{out_png.resolve()}'}});await b.close();}})();")
    subprocess.run(["node", "-e", js], check=True)
    return out_png


if __name__ == "__main__":
    for a in sys.argv[1:] or ["8"]:
        print(build(int(a)))
