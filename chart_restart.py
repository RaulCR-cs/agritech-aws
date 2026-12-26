"""draws assets/restart.png (and a dark one) from results/restart.json

  python -m experiments.restart_experiment
  python chart_restart.py

readings waiting on the sensors through a 3 hour internet outage, with the script killed and
started again along the way. one line keeps them in memory, one saves them to a file. same look
as chart_fleet.py
"""
import json
import pathlib

from chart_fleet import FONT, THEMES, text

W, LEFT, RIGHT, TOP, PLOT_H = 640, 52, 500, 112, 250
LINES = [("memory", "synced", ' stroke-dasharray="6 4"', "Kept in memory"),
         ("disk", "spread_300", "", "Saved to a file")]


def drops(run):
    """how far the pile fell at each restart, read off the timeline"""
    out = []
    for r in run["restart_hours"]:
        before = [n for h, n in run["timeline"] if h <= r][-1]
        after = next(n for h, n in run["timeline"] if h > r)
        out.append(before - after)
    return out


def svg(d, t):
    hours, (down, up) = d["hours"], d["down_hours"]
    runs = d["outage"]
    mem, disk = runs["memory"], runs["disk"]
    top = 25 * (max(n for r in runs.values() for _, n in r["timeline"]) // 25 + 1)
    x = lambda h: LEFT + h / hours * (RIGHT - LEFT)
    y = lambda v: TOP + (top - v) / top * PLOT_H
    bottom = TOP + PLOT_H
    out = [text(16, 26, "A restart wipes readings that are only kept in memory", t, 15, "ink", weight=600),
           text(16, 46, f"{d['sensors']} sensors, one reading each every {d['period_s'] // 60} minutes. The internet is "
                        f"down from hour {down:g} to hour {up:g}, and the script is", t),
           text(16, 63, "killed and started again three times. The line is how many readings are waiting to be sent.", t),
           f'<rect x="{LEFT}" y="{TOP}" width="{RIGHT - LEFT}" height="{PLOT_H}" fill="{t["panel"]}" rx="3"/>',
           f'<rect x="{x(down):.1f}" y="{TOP}" width="{x(up) - x(down):.1f}" height="{PLOT_H}" fill="{t["grid"]}" opacity="0.6"/>',
           text(x(2.75), TOP + 18, "internet down", t, 11, anchor="middle")]
    for v in range(0, top + 1, 25):
        if v:
            out.append(f'<line x1="{LEFT}" x2="{RIGHT}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{t["grid"]}"/>')
        out.append(text(LEFT - 8, y(v) + 4, str(v), t, 11, anchor="end"))
    for h in range(hours + 1):
        out.append(text(x(h), bottom + 17, str(h), t, 11, anchor="middle"))
    out.append(text((LEFT + RIGHT) / 2, bottom + 36, "hours", t, 11, anchor="middle"))
    for r in mem["restart_hours"]:
        out.append(f'<line x1="{x(r):.1f}" x2="{x(r):.1f}" y1="{TOP - 6}" y2="{bottom}" stroke="{t["ink2"]}" stroke-dasharray="2 3"/>')
        out.append(text(x(r), TOP - 11, "restart", t, 11, anchor="middle"))
    for key, colour, dash, _ in LINES:
        line, last = [f"M{x(0):.1f},{y(0):.1f}"], 0
        settled = dict(runs[key]["timeline"])    # last count at each instant, so a send that works draws nothing
        for h, n in settled.items():
            line.append(f"H{x(min(h, hours)):.1f}")
            if n != last:
                line.append(f"V{y(n):.1f}")
                last = n
        line.append(f"H{x(hours):.1f}")
        path = " ".join(line)
        out.append(f'<path d="{path}" fill="none" stroke="{t[colour]}" stroke-width="2.25" stroke-linejoin="round"{dash}/>')
    for r, gone in zip(mem["restart_hours"], drops(mem)):
        if gone:
            out.append(text(x(r) - 8, y(4), f"{gone} gone", t, 11.5, "ink", weight=600, anchor="end"))
    for i, (key, colour, dash, label) in enumerate(LINES):
        ly = TOP + 22 + i * 40
        run = runs[key]
        out.append(f'<line x1="{RIGHT + 8}" x2="{RIGHT + 22}" y1="{ly - 4}" y2="{ly - 4}" stroke="{t[colour]}" stroke-width="2.25"{dash}/>')
        out.append(text(RIGHT + 27, ly, label, t, 11.5, "ink", weight=600))
        out.append(text(RIGHT + 27, ly + 15, f"{run['stored']} of {run['taken']} arrived", t, 11))
    k = d["kills"]
    fy = bottom + 62
    out.append(text(16, fy, f"A separate run killed the script {k['disk']['kills']} times at random. The only readings a file "
                            "lost were still being written.", t, 11))
    out.append(text(16, fy + 16, f"Readings lost that way: {k['disk']['lost']} with a write ahead log, {k['default']['lost']} "
                                 "with SQLite's default journal, which is slower to write.", t, 11))
    out.append(text(16, fy + 32, "Real processes over real HTTP. The run in this chart used a clock 3,000 times fast. "
                                 "Source: results/restart.json.", t, 11))
    h = fy + 46
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" width="{W}" height="{h}" {FONT}>',
                      f'<rect width="{W}" height="{h}" fill="{t["surface"]}"/>', *out, "</svg>"])


def main():
    d = json.loads(pathlib.Path("results/restart.json").read_text())
    pathlib.Path("out").mkdir(exist_ok=True)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        for mode, t in THEMES.items():
            s = svg(d, t)
            pathlib.Path(f"out/restart-{mode}.svg").write_text(s, encoding="utf-8")
            path = "assets/restart.png" if mode == "light" else "assets/restart-dark.png"
            page = b.new_page(viewport={"width": W, "height": 300}, device_scale_factor=3)
            page.set_content(f"<!doctype html><meta charset='utf-8'><style>body{{margin:0}}svg{{display:block}}</style>{s}")
            page.locator("svg").screenshot(path=path)
            print("saved", path)
        b.close()


if __name__ == "__main__":
    main()
