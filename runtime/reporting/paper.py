"""Dependency-free, printable HTML and reusable vector figures for a recorded study."""

from __future__ import annotations

import math
from collections import Counter
from html import escape

ORIGIN = {"synthetic": "Simulated", "measured": "Measured", "unverified": "Unverified source"}
METRICS = {
    "specific_energy_absorption_J_per_g": "Specific energy absorption",
    "energy_density_50pct_MJ_per_m3": "Energy density at 50% strain",
    "energy_absorption_50pct_mJ": "Absorbed energy at 50% strain",
    "peak_force_N": "Peak force",
    "full_curve_peak_force_N": "Full curve peak",
}
STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#eaf0f4;color:#142d44;font:15px/1.55 system-ui,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1110px;margin:24px auto;background:#fff;padding:34px 5% 40px;padding-inline:clamp(22px,5vw,58px)}
header,footer,.line{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
header{border-bottom:2px solid #163753;padding-bottom:16px}
.brand{display:flex;align-items:center;gap:14px;letter-spacing:.02em}
.brand b{font-size:20px;letter-spacing:-.05em}.brand i{font-style:normal;color:#007875}
.brand span{border-left:1px solid #afbdc9;padding-left:14px}
a{color:#005e76;text-decoration-thickness:1px;text-underline-offset:4px}
nav{display:flex;align-items:center;gap:20px;font-size:14px;font-weight:600}
nav a:last-child{background:#10324d;color:#fff;padding:8px 14px;border-radius:5px;text-decoration:none}
h1,h2,h3{line-height:1.2;margin:0;letter-spacing:-.035em;text-wrap:balance}
h1{font-size:clamp(28px,3.6vw,42px);margin:10px 0 12px}h2{font-size:23px}h3{font-size:17px}
p{margin:7px 0 12px;max-width:86ch}code{font:13px/1.5 ui-monospace,monospace;overflow-wrap:anywhere}
.intro{margin:26px 0 14px}.intro code,small,footer,figcaption,.note{color:#465f74;font-size:13px}
.counts{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;border-block:1px solid #c7d3de;padding:14px 0;margin:20px 0}
.counts div{display:grid;gap:2px}.counts b{font-size:27px;line-height:1.2;letter-spacing:-.04em}
.counts span{font-size:13px;color:#425e74}
aside{padding:12px 17px;border-left:3px solid #bc7c18;background:#fff7e5;color:#60430c;font-size:14px}
section{margin-top:28px}section+section{border-top:1px solid #afc1cf;padding-top:24px}
.tag{font-size:12px;font-weight:650;letter-spacing:.075em;text-transform:uppercase;color:#066765}
.figures{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,350px),1fr));gap:24px;margin:20px 0}
figure{margin:0;min-width:0;break-inside:avoid;border-top:1px solid #a9becc;padding-top:11px}
figure svg{width:100%;display:block;max-height:295px}figcaption{margin-top:4px}
.scroller{overflow-x:auto;margin-top:12px}
table{width:100%;border-collapse:collapse;line-height:1.45;font-size:13px;text-align:right}
thead{border-block:1px solid #b5c7d3;background:#f0f5f7}
th,td{padding:9px 11px;border-bottom:1px solid #dce5ec;vertical-align:top;white-space:nowrap}
td:first-child,th:first-child{text-align:left}td.setting,th.setting{white-space:normal;text-align:left;overflow-wrap:anywhere;min-width:144px}
tr{break-inside:avoid}.methods{font-size:14px}footer{margin-top:28px;padding-top:14px;border-top:2px solid #173957}
@media(max-width:620px){main{margin:0;padding:18px 16px}.counts{grid-template-columns:1fr 1fr}.counts b{font-size:24px}
body{font-size:14px}h2{font-size:20px}th,td{padding:7px 8px}nav{width:100%;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:13px}nav a:last-child{padding:7px 10px}.figures{gap:18px}
.brand b{font-size:18px}figure svg{max-height:none}}
@page{size:A4;margin:13mm}
@media print{body{background:#fff;font-size:10pt}main{margin:0;padding:0;max-width:none}nav{display:none}
.figures{grid-template-columns:repeat(2,minmax(0,1fr));gap:10pt}.figures:has(figure:only-child){grid-template-columns:1fr}
.figures svg{max-height:170pt}.scroller{overflow:visible}th,td{padding:4pt;white-space:normal;overflow-wrap:anywhere}
table,figcaption,small,code,.note,.counts span{font-size:8pt}
table{line-height:1.25}th,td{padding:3pt}th:first-child,td:first-child{min-width:30pt}
footer{margin-top:10pt;padding-top:6pt}p{margin:5pt 0}.methods{break-inside:avoid}td.setting,th.setting{min-width:0}
.intro{margin:12pt 0}h1{font-size:22pt}h2{font-size:15pt}h3{font-size:12pt}
h1,h2,h3,.line{break-after:avoid}section{margin-top:14pt}.counts{padding:8pt 0;margin:10pt 0}
td:not(.setting){white-space:nowrap}
table[aria-label="Data provenance"] td:nth-child(3),table[aria-label="Data provenance"] td:last-child{white-space:normal}
.single header{padding-bottom:7pt}.single .intro{margin:7pt 0}.single h1{margin:3pt 0}
.single section{margin-top:7pt}
.single .figures{margin:7pt 0}.single .figures svg{max-height:126pt}
.single figure{padding-top:6pt}.single section+section{padding-top:6pt}
.single .methods{line-height:1.4}.single .methods code{font-size:8pt}
.single p{margin:4pt 0}.single .note{line-height:1.35}.single footer{font-size:8pt}
.single .counts{padding:4pt 0;margin:6pt 0}.single .scroller{margin-top:4pt}
.single footer{margin-top:5pt}.single .methods p{margin:3pt 0}
aside,.methods{font-size:9pt}.counts b{font-size:16pt}thead{display:table-header-group}}
"""


def text(v):
    return escape(str(v)) if v is not None else "—"


def fmt(v, digits=6):
    return f"{v:.{digits}g}" if v is not None else "—"


def words(key):
    return text(key).replace("_", " ")


def _chart(points, title, xlabel, ylabel, *, curve=False, limit=None):
    """No interpolation between separate specimens. A line follows one compression record."""
    xs, ys = zip(*points)
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if curve:
        y0 = min(0, y0)
    if x0 == x1:
        x0, x1 = x0 - 1, x1 + 1
    # Keep the scale legible when the recorded scores are very close.
    span = y1 - y0 or abs(y0) * 0.2 or 1.0
    base = 10.0 ** math.floor(math.log10(span / 4))
    step = next(f * base for f in (1, 2, 2.5, 5, 10) if f * base >= span / 4)
    lo = math.floor(y0 / step)
    hi = math.ceil(y1 / step)
    if lo == hi:
        lo, hi = lo - 1, hi + 1
    y0, y1 = lo * step, hi * step
    left, width, top, height = 90, 337, 34, 157

    def x(v):
        return left + (v - x0) / (x1 - x0) * width

    def y(v):
        return top + (y1 - v) / (y1 - y0) * height

    parts = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 456 248" role="img" '
            f'aria-label="{text(title)}" font-family="sans-serif" font-size="14" fill="#304e65">'
            f'<title>{text(title)}</title><text x="5" y="18">{text(ylabel)}</text>'
        )
    ]
    ticks = [i * step for i in range(lo, hi + 1)]
    precision = next((p for p in range(4, 10) if len({fmt(v, p) for v in ticks}) == len(ticks)), 10)
    for v in ticks:
        label = fmt(v, precision)
        size = min(14, 114 / len(label))
        parts.append(
            f'<path d="M{left} {y(v):.2f}h{width}" stroke="#d2dee6"/>'
            f'<text x="{left - 10}" y="{y(v) + 5:.2f}" font-size="{size:.1f}" text-anchor="end">{label}</text>'
        )
    if curve:
        xticks = [x0 + (x1 - x0) * i / 4 for i in range(5)]
        if limit and x0 < limit < x1:
            px = x(limit)
            anchor, delta = ("end", -6) if px > left + width / 2 else ("start", 6)
            parts.append(
                f'<path d="M{px:.2f} {top}v{height}" stroke="#8c5720" stroke-width="1.4" stroke-dasharray="5 4"/>'
                f'<text x="{px + delta:.2f}" y="{top + 17}" text-anchor="{anchor}" fill="#88490b">50% strain</text>'
            )
        line = " ".join(f"{x(a):.2f},{y(b):.2f}" for a, b in points)
        parts.append(f'<polyline points="{line}" fill="none" stroke="#255e9e" stroke-width="2.4"/>')
    else:
        xticks = (
            list(xs)
            if len(xs) <= 10
            else sorted({xs[round(i * (len(xs) - 1) / 5)] for i in range(6)})
        )
        for a, b in points:
            parts.append(
                f'<circle cx="{x(a):.2f}" cy="{y(b):.2f}" r="4.6" fill="#007a74">'
                f"<title>Cycle {a} · {fmt(b, 9)}</title></circle>"
            )
    last = -100
    for v in xticks:
        if x(v) - last >= (45 if curve or v >= 1000 else 28):
            parts.append(
                f'<text x="{x(v):.2f}" y="212" text-anchor="middle">{fmt(v, 4) if curve else v}</text>'
            )
            last = x(v)
    parts.append(
        f'<text x="{left + width / 2}" y="239" text-anchor="middle">{text(xlabel)}</text></svg>'
    )
    return "".join(parts)


def _table(headers, body, label, wide=1):
    def cells(row, tag):
        return (
            "<tr>"
            + "".join(
                f'<{tag} class="{"setting" if i == wide else ""}">{text(item)}</{tag}>'
                for i, item in enumerate(row)
            )
            + "</tr>"
        )

    return (
        f'<div class="scroller" tabindex="0" role="region" aria-label="{text(label)}">'
        f'<table aria-label="{text(label)}"><thead>{cells(headers, "th")}</thead><tbody>'
        + "".join(cells(row, "td") for row in body)
        + "</tbody></table></div>"
    )


def _settings(items):
    def label(key, value):
        stem, _, suffix = key.rpartition("_")
        unit = {"mm": " mm", "c": " °C", "deg": "°"}.get(suffix, "")
        name = (stem if unit else key).replace("_", " ")
        if key == "geometry_role":
            value = str(value).replace("_", " ")
        if type(value) is bool:
            value = "on" if value else "off"
        elif isinstance(value, list):
            value = " × ".join(fmt(v, 5) for v in value)
        elif isinstance(value, float):
            value = fmt(value, 5)
        return f"{name} {value}{unit}"

    return " · ".join(label(k, v) for k, v in sorted(items.items())) or "—"


def _figure(svg, title, caption):
    return f"<figure><h3>{text(title)}</h3>{svg}<figcaption>{text(caption)}</figcaption></figure>"


def _series(index, group, rows, figures):
    name = METRICS.get(group["metric"], group["metric"].replace("_", " ").capitalize())
    unit = (group["unit"] or "score").replace("m3", "m³")
    scores = [(r["cycle"], r["measurement"]["score"]) for r in rows]
    ref = next((r for r in rows if r.get("curve")), None)
    lead = f"{text(group['geometry'])} · {ORIGIN[group['origin']]}"
    if len(scores) == 1:
        detail = f"Cycle {scores[0][0]} recorded {fmt(scores[0][1], 8)} {text(unit)}."
    else:
        detail = (
            f"{len(scores)} cycles ranged from {fmt(group['minimum'])} to {fmt(group['maximum'])} "
            f"{text(unit)}. Median {fmt(group['median'])} {text(unit)}."
        )
    parts = [
        f'<section><div class="line"><h2>{text(name)}</h2><span class="tag">{lead}</span></div><p>{detail}</p>'
    ]
    if group["conditions"] > 1:
        parts.append(
            f'<p class="note">Operating conditions varied across {group["conditions"]} settings. '
            "The range describes the recorded trials. It cannot isolate a design effect.</p>"
        )
    if (
        group["unique_inputs"] == 1
        and len(scores) > 1
        and group["metric"] == "specific_energy_absorption_J_per_g"
    ):
        energies = {r["measurement"].get("energy_absorption_50pct_mJ") for r in rows}
        masses = [r["measurement"]["mass_g"] for r in rows]
        if (
            len(energies) == 1
            and None not in energies
            and all(masses)
            and min(masses) != max(masses)
        ):
            parts.append(
                f"<p>Every trial used {fmt(next(iter(energies)))} mJ of absorbed energy. "
                f"Mass varied from {fmt(min(masses))} to {fmt(max(masses))} g, changing the energy per gram.</p>"
            )
    parts.append('<div class="figures">')
    if len(scores) > 1:
        title = "Objective by cycle"
        svg = _chart(scores, title, "Cycle", unit)
        figures[f"figures/{index:02d}-objective.svg"] = svg
        parts.append(
            _figure(
                svg,
                title,
                "Each dot marks a recorded score. Cycle numbers follow the original run.",
            )
        )
    if ref:
        title = f"Compression response · cycle {ref['cycle']}"
        gauge = ref["geometry"].get("gauge_length_mm")
        svg = _chart(
            ref["curve"],
            title,
            "Travel (mm)",
            "Force (N)",
            curve=True,
            limit=gauge / 2 if gauge else None,
        )
        figures[f"figures/{index:02d}-force.svg"] = svg
        parts.append(
            _figure(
                svg,
                title,
                f"{ref['replay']['points']:,} samples relative to the first reading. "
                "The line follows the full recorded travel.",
            )
        )
    parts.append("</div>")
    settings = rows[0]["design"]["settings"]
    common = {
        k: v for k, v in settings.items() if all(r["design"]["settings"].get(k) == v for r in rows)
    }
    if common:
        parts.append(f'<p class="note">{text(_settings(common))}</p>')

    def trial(r):
        m = r["measurement"]
        variables = {k: v for k, v in r["design"]["settings"].items() if k not in common}
        variables.update(r["design"]["parameters"])
        return (
            r["cycle"],
            _settings(variables),
            fmt(m.get("mass_g")),
            fmt(m.get("full_curve_peak_force_N")),
            fmt(m.get("energy_absorption_50pct_mJ")),
            fmt(m["score"], 8),
        )

    parts.append(
        _table(
            [
                "Cycle",
                "Recorded settings",
                "Mass (g)",
                "Full peak (N)",
                "Work 50% (mJ)",
                f"Score ({unit})",
            ],
            map(trial, rows),
            "Cycle measurements",
        )
    )
    if group["repeats"]:
        parts.append("<h3>Repeated settings</h3>")
        parts.append(
            _table(
                ["Cycles", "Mean", "Sample SD", "Standard error", "Flagged cycles"],
                [
                    (
                        ", ".join(map(str, t["cycles"])),
                        fmt(t["mean"]),
                        fmt(t["sample_sd"]),
                        fmt(t["standard_error"]),
                        ", ".join(map(str, t["flagged_cycles"])) or "None",
                    )
                    for t in group["repeats"]
                ],
                "Repeatability",
                wide=0,
            )
        )
        parts.append(
            '<p class="note">Only measured trials with distinct raw files enter repeat statistics. '
            "Standard error is sample SD divided by √n. With five or more repeats, the 1.5 × IQR rule flags "
            "unusual scores without removing them.</p>"
        )
    if test := group["contrast"]:
        parts.append(
            f"<p>Exploratory two-sided permutation test across two repeated settings. "
            f"Absolute mean difference {fmt(test['absolute_difference'])} {text(unit)}, "
            f"p = {fmt(test['p_two_sided'])} across {test['permutations']} allocations. "
            "Interpret only if trials are independent and exchangeable.</p>"
        )
    if not group["repeats"]:
        parts.append(
            '<p class="note">Repeatability requires multiple independent measurements at the same settings.</p>'
        )
    return "".join(parts) + "</section>"


def render(report, *, web=False):
    figures = {}
    rows = report["trials"]
    run = text(report["run_id"])
    origins = report["origins"]
    n = len(rows)
    lead = " · ".join(f"{count} {ORIGIN[key].lower()}" for key, count in sorted(origins.items()))
    names = {g["geometry"] for g in report["groups"]}
    title = (
        words(next(iter(names))).capitalize() + " study"
        if len(names) == 1
        else "Experiment results"
    )
    meshes = {r["mesh"]["sha256"]: r["mesh"]["size_bytes"] for r in rows if "mesh" in r}
    link = (
        f'<a href="reproduction.zip?meshes=true" download>ZIP + STL · {sum(meshes.values()) / 1e6:.1f} MB</a>'
        if meshes
        else ""
    )
    links = (
        (
            '<nav aria-label="Export"><a href="report.json" download>JSON</a>'
            + link
            + '<a href="reproduction.zip" download>Download ZIP ↓</a></nav>'
        )
        if web
        else ""
    )
    layout = "single" if n == 1 else "series"
    parts = [
        (
            f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{title} · {run} · AX4LAB</title><style>{STYLE}</style></head><body><main class="{layout}">'
            f'<header><div class="brand"><b>AX<i>4</i>LAB</b><span>Research report</span></div>{links}</header>'
            f'<div class="intro"><code>{run}</code><h1>{title}</h1>'
            f'<span class="tag">{lead or "No verified measurements"}</span></div>'
        )
    ]
    counts = [
        (n, "Recorded cycles"),
        (report["included"], "Included scores"),
        (report["unique_inputs"], "Distinct raw files"),
        (n - report["included"], "Excluded cycles"),
    ]
    parts.append(
        '<div class="counts">'
        + "".join(f"<div><b>{v}</b><span>{k}</span></div>" for v, k in counts)
        + "</div>"
    )
    notices = []
    if report["repeated_inputs"]:
        grouped = Counter(r["measurement"]["csv_sha256"] for r in rows if r["measurement"])
        repeated = sum(v for v in grouped.values() if v > 1)
        notices.append(
            f"<strong>{repeated} cycles share raw data.</strong> Identical files count once by SHA-256. "
            "The scores remain visible and do not count as independent repeats."
        )
    if origins.get("synthetic"):
        notices.append("Simulation results cannot establish a physical performance gain.")
    if origins.get("unverified"):
        notices.append("The measurement source could not be confirmed for some cycles.")
    if notices:
        parts.append("<aside>" + " ".join(notices) + "</aside>")
    by_id = {r["cycle"]: r for r in rows}
    for index, group in enumerate(report["groups"], 1):
        parts.append(_series(index, group, [by_id[i] for i in group["cycles"]], figures))
    parts.append("<section><h2>Evidence by cycle</h2>")
    refs = sum(r.get("mesh", {}).get("role") == "reference" for r in rows)
    if refs:
        parts.append(
            '<p class="note">Reference meshes describe the intended geometry. Manufactured dimensions require a separate measurement.</p>'
        )
    if report["preview_cycle"]:
        parts.append(
            f"<p>Cycle {report['preview_cycle']} was a design preview. It is outside the trial count.</p>"
        )

    def record(r):
        m = r["measurement"] or {}
        warnings = [s.replace("_", " ") for s in r["warnings"] if s != "reused_input"]
        note = r.get("excluded") or ", ".join(warnings) or "Included"
        if r.get("replay", {}).get("source") == "unavailable":
            note += " · archived values only"
        return (
            r["cycle"],
            r.get("specimen_id"),
            m.get("test_no"),
            r.get("replay", {}).get("source"),
            (m.get("csv_sha256") or "")[:12] or None,
            note,
        )

    parts.append(
        _table(
            ["Cycle", "Specimen", "Test", "Recalculated from", "Raw SHA-256", "Review"],
            map(record, rows),
            "Data provenance",
        )
    )
    total = sum(bool(r.get("replay", {}).get("computed")) for r in rows)
    mismatches = sum(bool(r.get("replay", {}).get("mismatches")) for r in rows)
    parts.append(
        f'<section class="methods"><h2>Analysis and reproduction</h2>'
        f"<p>Recalculated compression metrics for {total} of {n} {'cycle' if n == 1 else 'cycles'}. "
        f"{mismatches} {'cycle differs' if mismatches == 1 else 'cycles differ'} from archived metrics. "
        "Scores come from the archived objective.</p>"
        "<p>Work integrates baseline-corrected force over travel up to 50% strain using trapezoids. "
        "Specific energy divides work in joules by mass in grams. Full peak uses the original load channel. "
        "Each plot uses the first available curve. Dashes mark missing values.</p>"
        "<p>Extract the package and run <code>python reproduce.py</code> with Python 3.11 or newer. "
        "This checks file digests and rebuilds the analysis. "
        "See <code>study.json</code> for design settings and stage records, and <code>cycles.csv</code> for the table.</p>"
        "</section></section><footer>AX4LAB · Archived experiment<code>"
        + run
        + "</code></footer></main></body></html>"
    )
    return "".join(parts), figures
