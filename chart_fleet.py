"""Draws assets/fleet.png (and a dark version) from results/fleet.json.

  python -m experiments.fleet_experiment
  python chart_fleet.py

One line per send schedule: the share of readings lost as the fleet grows. Plain SVG built
from the numbers, then Playwright turns it into PNGs.
"""
import json
import math
import pathlib

THEMES = {
    "light": dict(surface="#e0e2de", panel="#eceeea", ink="#0f0f12", ink2="#4c5157", grid="#d0d3ce",
                  synced="#a7802f", spread_30="#7f97a2", spread_300="#3f5a65"),
    "dark": dict(surface="#0f0f12", panel="#18191d", ink="#e0e2de", ink2="#9a9fa5", grid="#2a2c31",
                 synced="#c49a45", spread_30="#99adb6", spread_300="#6f8c99"),
}
NAMES = {"synced": "All send at :00", "spread_30": "Spread over 30 s", "spread_300": "Spread over 5 min"}
DASH = {"synced": "", "spread_30": ' stroke-dasharray="6 4"', "spread_300": ' stroke-dasharray="1.5 3.5"'}
W, LEFT, RIGHT, TOP, PLOT_H = 640, 52, 500, 96, 250
FONT = "font-family=\"'Segoe UI', system-ui, -apple-system, sans-serif\""


def text(x, y, s, t, size=11.5, color="ink2", anchor="start", weight=400):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}" fill="{t[color]}">{s}</text>')


def svg(d, t):
    fleets = [r["fleet"] for r in d["schedules"]["synced"]]
    lo, hi = math.log10(fleets[0]), math.log10(fleets[-1])
    x = lambda n: LEFT + (math.log10(n) - lo) / (hi - lo) * (RIGHT - LEFT)
    y = lambda p: TOP + (100 - p) / 100 * PLOT_H
    bottom = TOP + PLOT_H
    by_n = {s: {r["fleet"]: r for r in rows} for s, rows in d["schedules"].items()}
    cap_avg = int(d["cap_rate"] * d["period_s"])
    out = [text(16, 26, "Same sensors, same API cap. Only the send time changes.", t, 15, "ink", weight=600),
           text(16, 46, f"Each sensor sends one reading every {d['period_s'] // 60} minutes to an API capped at "
                        f"{d['cap_rate']:g} a second (burst {d['cap_burst']}).", t),
           text(16, 63, f"Share of readings lost after {d['retries']} retries, average of {d['seeds']} "
                        "simulated rounds per point.", t),
           f'<rect x="{LEFT}" y="{TOP}" width="{RIGHT - LEFT}" height="{PLOT_H}" fill="{t["panel"]}" rx="3"/>']
    for p in (0, 25, 50, 75, 100):
        if p:
            out.append(f'<line x1="{LEFT}" x2="{RIGHT}" y1="{y(p):.1f}" y2="{y(p):.1f}" stroke="{t["grid"]}"/>')
        out.append(text(LEFT - 8, y(p) + 4, f"{p}%", t, 11, anchor="end"))
    for n in fleets:
        if n == 1200:  # too close to 1,500 to label on a log axis
            continue
        out.append(text(x(n), bottom + 17, f"{n:,}", t, 11, anchor="middle"))
    out.append(text((LEFT + RIGHT) / 2, bottom + 36, "sensors in the fleet (log scale)", t, 11, anchor="middle"))
    # The most the cap could carry if the sensors took perfect turns.
    out.append(f'<line x1="{x(cap_avg):.1f}" x2="{x(cap_avg):.1f}" y1="{TOP}" y2="{bottom}" stroke="{t["ink2"]}" stroke-dasharray="2 3"/>')
    out.append(text(x(cap_avg) - 6, y(16), f"{cap_avg:,} = {d['cap_rate']:g}/s &#215; {d['period_s']} s, the most", t, 11, anchor="end"))
    out.append(text(x(cap_avg) - 6, y(16) + 15, "it could take with perfect turns", t, 11, anchor="end"))
    for s in ("spread_300", "spread_30", "synced"):
        pts = [(x(r["fleet"]), y(r["lost_pct"])) for r in d["schedules"][s]]
        path = " ".join(f"{'M' if i == 0 else 'L'}{px:.1f},{py:.1f}" for i, (px, py) in enumerate(pts))
        out.append(f'<path d="{path}" fill="none" stroke="{t["panel"]}" stroke-width="5" stroke-linejoin="round"/>')
        out.append(f'<path d="{path}" fill="none" stroke="{t[s]}" stroke-width="2.25" stroke-linejoin="round"'
                   f' stroke-linecap="round"{DASH[s]}/>')
        for px, py in pts:
            out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" fill="{t[s]}" stroke="{t["panel"]}" stroke-width="1.5"/>')
        last = d["schedules"][s][-1]
        ly = y(last["lost_pct"]) + 4 + {"synced": -6, "spread_30": 6, "spread_300": 0}[s]
        out.append(f'<line x1="{RIGHT + 6}" x2="{RIGHT + 20}" y1="{ly - 4:.1f}" y2="{ly - 4:.1f}" stroke="{t[s]}" stroke-width="2.25"{DASH[s]}/>')
        out.append(text(RIGHT + 25, ly, NAMES[s], t, 11.5, "ink", weight=600))
        out.append(text(RIGHT + 25, ly + 14, f"{last['lost_pct']:.1f}% lost at {last['fleet']:,}", t, 11))
    # Call out 100 sensors, where the gap is easiest to read.
    syn, spr = by_n["synced"][100], by_n["spread_300"][100]
    cx, cy = x(100), y(syn["lost_pct"])
    out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="6" fill="none" stroke="{t["ink"]}" stroke-width="1.25"/>')
    out.append(text(cx - 10, cy - 34, f"100 sensors at :00: {syn['lost_pct']:.1f}% lost.", t, 11.5, "ink", anchor="end", weight=600))
    out.append(text(cx - 10, cy - 19, f"Spread over 5 min: {spr['lost_pct']:g}% lost.", t, 11.5, "ink", anchor="end"))
    chk = next(c for c in d["check"] if c["schedule"] == "synced" and c["fleet"] == 100)
    real = ", ".join(f"{v:g}" for v in chk["real_lost_pct"])
    fy = bottom + 62
    out.append(text(16, fy, f"Checked over real HTTP against the local API: 100 synced sensors lost {real}% in "
                            f"{len(chk['real_lost_pct'])} runs (simulated {chk['sim_lost_pct']:.1f}%).", t, 11))
    out.append(text(16, fy + 16, "The local server answers one request at a time, so it soaks up a little of each wave. "
                                 "Source: results/fleet.json.", t, 11))
    h = fy + 30
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" width="{W}" height="{h}" {FONT}>',
                      f'<rect width="{W}" height="{h}" fill="{t["surface"]}"/>', *out, "</svg>"])


def main():
    d = json.loads(pathlib.Path("results/fleet.json").read_text())
    pathlib.Path("out").mkdir(exist_ok=True)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        for mode, t in THEMES.items():
            s = svg(d, t)
            pathlib.Path(f"out/fleet-{mode}.svg").write_text(s, encoding="utf-8")
            path = "assets/fleet.png" if mode == "light" else "assets/fleet-dark.png"
            page = b.new_page(viewport={"width": W, "height": 300}, device_scale_factor=3)
            page.set_content(f"<!doctype html><meta charset='utf-8'><style>body{{margin:0}}svg{{display:block}}</style>{s}")
            page.locator("svg").screenshot(path=path)
            print("saved", path)
        b.close()


if __name__ == "__main__":
    main()
