"""draws assets/backlog.png (and a dark one) from results/backlog.json

  python -m experiments.backlog_experiment
  python chart_backlog.py

how many readings each sensor is still sitting on after every 5 min round, over two hours,
sending one reading per request vs up to 25. same look as chart_fleet.py
"""
import json
import pathlib
from decimal import ROUND_HALF_UP, Decimal

from chart_fleet import FONT, THEMES, text

# (result key, fleet, color key, dash, label)
LINES = [
    ("hold/synced", 200, "synced", "", "200, one at a time"),
    ("hold/synced", 100, "synced", ' stroke-dasharray="6 4"', "100, one at a time"),
    ("batch/synced", 200, "spread_300", "", "200, batched"),
    ("batch/synced", 100, "spread_300", ' stroke-dasharray="6 4"', "100, batched"),
]
W, LEFT, RIGHT, TOP, PLOT_H = 640, 52, 450, 96, 250


def one(x):
    """one decimal place, halves going up like the README"""
    return str(Decimal(str(x)).quantize(Decimal("0.1"), ROUND_HALF_UP))


def svg(d, t):
    rounds, period = d["rounds"], d["period_s"]
    minutes = [(k + 1) * period / 60 for k in range(rounds)]
    rows = {(key, r["fleet"]): r for key, rs in d["results"].items() for r in rs}
    series = {(k, n): [h / n for h in rows[(k, n)]["held_by_round"]] for k, n, *_ in LINES}
    top = 2 * ((max(max(v) for v in series.values()) // 2) + 1)
    x = lambda m: LEFT + m / minutes[-1] * (RIGHT - LEFT)
    y = lambda v: TOP + (top - v) / top * PLOT_H
    bottom = TOP + PLOT_H
    out = [text(16, 26, "Sending held readings together shrinks the pile", t, 15, "ink", weight=600),
           text(16, 46, f"Every sensor sends at :00 and the API takes {d['cap_rate']:g} requests a second. "
                        f"Batched means up to {d['batch']} readings in one request.", t),
           text(16, 63, f"Readings each sensor is still holding after every {period // 60} minute round, "
                        f"average of {d['seeds']} simulated runs.", t),
           f'<rect x="{LEFT}" y="{TOP}" width="{RIGHT - LEFT}" height="{PLOT_H}" fill="{t["panel"]}" rx="3"/>']
    for v in range(0, int(top) + 1, 2):
        if v:
            out.append(f'<line x1="{LEFT}" x2="{RIGHT}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{t["grid"]}"/>')
        out.append(text(LEFT - 8, y(v) + 4, str(v), t, 11, anchor="end"))
    for m in range(0, int(minutes[-1]) + 1, 30):
        out.append(text(x(m), bottom + 17, f"{m}", t, 11, anchor="middle"))
    out.append(text((LEFT + RIGHT) / 2, bottom + 36, "minutes since the first round", t, 11, anchor="middle"))
    label_y = {}
    for key, n, colour, dash, label in LINES:
        pts = [(x(0), y(0))] + [(x(m), y(v)) for m, v in zip(minutes, series[(key, n)])]
        path = " ".join(f"{'M' if i == 0 else 'L'}{px:.1f},{py:.1f}" for i, (px, py) in enumerate(pts))
        out.append(f'<path d="{path}" fill="none" stroke="{t["panel"]}" stroke-width="5" stroke-linejoin="round"/>')
        out.append(f'<path d="{path}" fill="none" stroke="{t[colour]}" stroke-width="2.25" stroke-linejoin="round"'
                   f' stroke-linecap="round"{dash}/>')
        last = series[(key, n)][-1]
        ly = y(last) + 4
        while any(abs(ly - o) < 30 for o in label_y.values()):  # keep end labels from overlapping
            ly -= 30
        label_y[(key, n)] = ly
        r = rows[(key, n)]
        out.append(f'<line x1="{RIGHT + 6}" x2="{RIGHT + 20}" y1="{ly - 4:.1f}" y2="{ly - 4:.1f}" stroke="{t[colour]}" stroke-width="2.25"{dash}/>')
        out.append(text(RIGHT + 25, ly, label, t, 11.5, "ink", weight=600))
        out.append(text(RIGHT + 25, ly + 14, f"{last:.1f} held, {one(r['held_at_end_pct'])}% unsent", t, 11))
    old, new = rows[("hold/synced", 100)], rows[("batch/synced", 100)]
    fy = bottom + 62
    out.append(text(16, fy, f"After two hours 100 batched sensors still hold {one(new['held_at_end_pct'])}% of their readings, "
                            f"down from {one(old['held_at_end_pct'])}%.", t, 11))
    out.append(text(16, fy + 16, f"The API used only {new['cap_used_pct']:g}% of its limit, because it still refuses "
                                 "most of the rush at :00.", t, 11))
    spread = rows[("batch/spread_300", 1500)]
    out.append(text(16, fy + 32, f"Spreading sends over 5 minutes works better: 1,500 batched sensors end with "
                                 f"{one(spread['held_at_end_pct'])}% unsent. Source: results/backlog.json.", t, 11))
    h = fy + 46
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" width="{W}" height="{h}" {FONT}>',
                      f'<rect width="{W}" height="{h}" fill="{t["surface"]}"/>', *out, "</svg>"])


def main():
    d = json.loads(pathlib.Path("results/backlog.json").read_text())
    pathlib.Path("out").mkdir(exist_ok=True)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        for mode, t in THEMES.items():
            s = svg(d, t)
            pathlib.Path(f"out/backlog-{mode}.svg").write_text(s, encoding="utf-8")
            path = "assets/backlog.png" if mode == "light" else "assets/backlog-dark.png"
            page = b.new_page(viewport={"width": W, "height": 300}, device_scale_factor=3)
            page.set_content(f"<!doctype html><meta charset='utf-8'><style>body{{margin:0}}svg{{display:block}}</style>{s}")
            page.locator("svg").screenshot(path=path)
            print("saved", path)
        b.close()


if __name__ == "__main__":
    main()
