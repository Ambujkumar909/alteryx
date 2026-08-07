"""Velocity chart engine — 23 chart types rendered as designed, self-contained SVG.

Single source of truth: the Chart tool preview AND rendered reports both call
svg_chart(). No JS, no CDN.

SMART DATA PREP (works on raw fact tables, not just pre-summarized data):
 - categorical charts AUTO-AGGREGATE (sum y per x) and sort by value
 - pie/donut/funnel/treemap/polar cap categories with an 'Other' bucket
 - candlestick auto-derives OHLC (first/max/min/last of y per x) when no
   open/high/low/close columns are configured
 - line/area/waterfall aggregate duplicate x labels preserving first-seen order

DESIGN: gradient bars, value labels, conditional label rotation, axis titles,
legends, heatmap color scale, formatted numbers.
"""
from __future__ import annotations
import html
import math
from typing import Any

PAL = ["#7c3aed", "#06b6d4", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#3b82f6",
       "#ec4899", "#14b8a6", "#eab308", "#6366f1", "#f97316"]
OTHER_COLOR = "#c3c6d1"
UP, DOWN = "#10b981", "#ef4444"
GRID = "#edeef5"
AXIS = "#c9cbd8"
TXT = "#5b5e6e"
TITLE = "#33364a"


def esc(s: Any) -> str:
    return html.escape("" if s is None else str(s))


def _num(v: Any) -> float | None:
    try:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return float(str(v).replace(",", "").replace("$", "").replace("₹", "").replace("€", "").replace("£", ""))
    except (TypeError, ValueError):
        return None


def _empty(msg: str = "No plottable data.") -> str:
    return f'<div class="v-empty">{esc(msg)}</div>'


def _fmt(v: float) -> str:
    if v is None:
        return "—"
    a = abs(v)
    if a >= 1_000_000_000:
        return f"{v/1_000_000_000:,.1f}B"
    if a >= 1_000_000:
        return f"{v/1_000_000:,.1f}M"
    if a >= 10_000:
        return f"{v/1000:,.0f}k"
    if float(v).is_integer():
        return f"{v:,.0f}"
    return f"{v:,.1f}" if a >= 10 else f"{v:,.2f}"


# ------------------------------ data preparation ------------------------------
def _agg(rows: list[dict], x: str, y: str, cap: int = 40, sort: bool = True,
         other: bool = False) -> list[tuple[str, float]]:
    """Aggregate (sum) y per distinct x — charts must work on RAW fact tables.
    sort=True orders by value desc; other=True folds the tail into 'Other'."""
    acc: dict[str, float] = {}
    order: list[str] = []
    for r in rows:
        v = _num(r.get(y))
        if v is None:
            continue
        lb = str(r.get(x, ""))
        if lb not in acc:
            acc[lb] = 0.0
            order.append(lb)
        acc[lb] += v
    pts = [(lb, acc[lb]) for lb in (sorted(acc, key=lambda k: -abs(acc[k])) if sort else order)]
    if len(pts) > cap:
        if other:
            tail = sum(v for _, v in pts[cap - 1:])
            pts = pts[:cap - 1] + [("Other", tail)]
        else:
            pts = pts[:cap]
    return pts


def _series_pivot(rows: list[dict], x: str, y: str, series: str, cap: int = 30):
    labels: list[str] = []
    snames: list[str] = []
    idx: dict[str, int] = {}
    sidx: dict[str, int] = {}
    vals: list[list[float]] = []
    for r in rows:
        v = _num(r.get(y))
        if v is None:
            continue
        lb, sn = str(r.get(x, "")), str(r.get(series, ""))
        if lb not in idx:
            idx[lb] = len(labels)
            labels.append(lb)
            vals.append([0.0] * len(snames))
        if sn not in sidx:
            if len(snames) >= 10:
                continue
            sidx[sn] = len(snames)
            snames.append(sn)
            for row_ in vals:
                row_.append(0.0)
        vals[idx[lb]][sidx[sn]] += v
    # order labels by total desc, cap
    totals = [sum(abs(v) for v in row) for row in vals]
    order = sorted(range(len(labels)), key=lambda i: -totals[i])[:cap]
    order.sort()  # keep stable-ish original order among the kept
    return [labels[i] for i in order], snames, [vals[i] for i in order]


class _S:
    def __init__(self, w: int = 840, h: int = 380):
        self.w, self.h = w, h
        self.p = [
            f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" '
            'font-family="Inter,Segoe UI,Arial,sans-serif">',
            '<defs>'
            '<linearGradient id="vgrad" x1="0" y1="0" x2="0" y2="1">'
            '<stop offset="0" stop-color="#8b5cf6"/><stop offset="1" stop-color="#6d28d9"/></linearGradient>'
            '<linearGradient id="vgradh" x1="0" y1="0" x2="1" y2="0">'
            '<stop offset="0" stop-color="#6d28d9"/><stop offset="1" stop-color="#8b5cf6"/></linearGradient>'
            '<linearGradient id="varea" x1="0" y1="0" x2="0" y2="1">'
            '<stop offset="0" stop-color="#7c3aed" stop-opacity="0.35"/>'
            '<stop offset="1" stop-color="#7c3aed" stop-opacity="0.02"/></linearGradient>'
            '</defs>',
        ]

    def add(self, frag: str) -> None:
        self.p.append(frag)

    def text(self, x: float, y: float, s: str, size: float = 11, fill: str = TXT,
             anchor: str = "middle", rot: float | None = None, weight: str = "") -> None:
        tr = f' transform="rotate({rot} {x:.0f} {y:.0f})"' if rot is not None else ""
        wt = f' font-weight="{weight}"' if weight else ""
        self.p.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}"{tr}{wt}>{esc(s)}</text>')

    def done(self) -> str:
        self.p.append("</svg>")
        return "".join(self.p)


def _frame(s: _S, vmin: float, vmax: float, ml: int, mr: int, mt: int, mb: int,
           ytitle: str = ""):
    pw, ph = s.w - ml - mr, s.h - mt - mb
    if vmax == vmin:
        vmax = vmin + 1
    span = vmax - vmin
    # pad the top a little so bars/labels don't kiss the edge
    vmax += span * 0.06
    span = vmax - vmin

    def sy(v: float) -> float:
        return mt + ph - (v - vmin) / span * ph
    for t in range(5):
        gv = vmin + span * t / 4
        gy = sy(gv)
        s.add(f'<line x1="{ml}" y1="{gy:.1f}" x2="{s.w - mr}" y2="{gy:.1f}" stroke="{GRID}"/>')
        s.text(ml - 8, gy + 4, _fmt(gv), size=10.5, anchor="end")
    if ytitle:
        s.text(14, mt + ph / 2, ytitle[:26], size=11.5, fill=TITLE, weight="600", rot=-90)
    return pw, ph, sy


def _xlabels(s: _S, labels: list[str], xs: list[float], mb: int, xtitle: str = "") -> None:
    n = len(labels)
    maxlen = max((len(l_) for l_ in labels), default=0)
    rotate = n > 8 or maxlen > 10
    every = max(1, n // 16)
    for i in range(0, n, every):
        if rotate:
            s.text(xs[i], s.h - mb + 16, labels[i][:16], size=10.5, anchor="end", rot=-35)
        else:
            s.text(xs[i], s.h - mb + 17, labels[i][:14], size=11, anchor="middle")
    if xtitle:
        s.text(s.w / 2, s.h - 6, xtitle[:40], size=11.5, fill=TITLE, weight="600")


def _legend(s: _S, names: list[str], ml: int) -> None:
    x = ml
    for i, nm in enumerate(names[:8]):
        s.add(f'<circle cx="{x + 5}" cy="11" r="5" fill="{PAL[i % len(PAL)]}"/>')
        s.text(x + 14, 15, nm[:18], anchor="start", fill=TITLE, size=11, weight="500")
        x += 26 + min(len(nm), 18) * 6.4


# --------------------------------- renderers ---------------------------------
def _bars(cfg, rows, horizontal=False) -> str:
    pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=40)
    if not pts:
        return _empty()
    s = _S()
    vals = [v for _, v in pts]
    vmax, vmin = max(max(vals), 0), min(min(vals), 0)
    if horizontal:
        ml, mr, mt, mb = 150, 60, 16, 34
        pw, ph = s.w - ml - mr, s.h - mt - mb
        span = (vmax - vmin) or 1
        span *= 1.06
        sx = lambda v: ml + (v - vmin) / span * pw  # noqa: E731
        n = len(pts)
        step = ph / n
        bh = min(max(step * 0.66, 3), 30)
        for t in range(5):
            gv = vmin + span * t / 4
            gx = sx(gv)
            s.add(f'<line x1="{gx:.1f}" y1="{mt}" x2="{gx:.1f}" y2="{s.h - mb}" stroke="{GRID}"/>')
            s.text(gx, s.h - mb + 15, _fmt(gv), size=10.5)
        base = sx(max(vmin, 0))
        for i, (lb, v) in enumerate(pts):
            xv = sx(v)
            x0, w = (base, xv - base) if v >= 0 else (xv, base - xv)
            y = mt + step * i + (step - bh) / 2
            s.add(f'<rect class="v-bar" x="{x0:.1f}" y="{y:.1f}" width="{max(w,1):.1f}" height="{bh:.1f}" rx="4" fill="url(#vgradh)"><title>{esc(lb)}: {_fmt(v)}</title></rect>')
            s.text(ml - 8, y + bh / 2 + 4, lb[:22], size=11, anchor="end")
            if len(pts) <= 20:
                s.text(x0 + w + 6, y + bh / 2 + 4, _fmt(v), size=10.5, anchor="start", fill=TITLE, weight="600")
        return s.done()
    ml, mr, mt, mb = 64, 20, 24, 66
    pw, ph, sy = _frame(s, vmin, vmax, ml, mr, mt, mb, ytitle=str(cfg.get("y", "")))
    n = len(pts)
    step = pw / n
    bw = min(max(step * 0.64, 3), 64)
    base = sy(max(vmin, 0))
    xs = [ml + step * (i + 0.5) for i in range(n)]
    for i, (lb, v) in enumerate(pts):
        y = sy(v)
        top, hg = (y, base - y) if v >= 0 else (base, y - base)
        s.add(f'<rect class="v-bar" x="{xs[i] - bw / 2:.1f}" y="{top:.1f}" width="{bw:.1f}" height="{max(hg,1):.1f}" rx="4" fill="url(#vgrad)"><title>{esc(lb)}: {_fmt(v)}</title></rect>')
        if n <= 14:
            s.text(xs[i], (y - 6) if v >= 0 else (y + 14), _fmt(v), size=10.5, fill=TITLE, weight="600")
    _xlabels(s, [p[0] for p in pts], xs, mb, xtitle=str(cfg.get("x", "")))
    s.add(f'<line x1="{ml}" y1="{base:.1f}" x2="{s.w - mr}" y2="{base:.1f}" stroke="{AXIS}"/>')
    return s.done()


def _bar_multi(cfg, rows, stacked: bool) -> str:
    series = cfg.get("series") or ""
    if not series:
        return _bars(cfg, rows)
    labels, snames, vals = _series_pivot(rows, cfg.get("x", ""), cfg.get("y", ""), series)
    if not labels or not snames:
        return _empty()
    s = _S()
    if stacked:
        tops = [sum(v for v in row if v > 0) for row in vals]
        bots = [sum(v for v in row if v < 0) for row in vals]
        vmax, vmin = max(tops + [0]), min(bots + [0])
    else:
        flat = [v for row in vals for v in row]
        vmax, vmin = max(max(flat), 0), min(min(flat), 0)
    ml, mr, mt, mb = 64, 20, 30, 66
    pw, ph, sy = _frame(s, vmin, vmax, ml, mr, mt, mb, ytitle=str(cfg.get("y", "")))
    n = len(labels)
    step = pw / n
    xs = [ml + step * (i + 0.5) for i in range(n)]
    base = sy(max(vmin, 0))
    if stacked:
        bw = min(max(step * 0.6, 3), 58)
        for i, row in enumerate(vals):
            acc_p = acc_n = 0.0
            for j, v in enumerate(row):
                if v == 0:
                    continue
                if v > 0:
                    y0, y1 = sy(acc_p + v), sy(acc_p)
                    acc_p += v
                else:
                    y0, y1 = sy(acc_n), sy(acc_n + v)
                    acc_n += v
                s.add(f'<rect class="v-bar" x="{xs[i] - bw / 2:.1f}" y="{min(y0, y1):.1f}" width="{bw:.1f}" height="{max(abs(y1 - y0),1):.1f}" rx="2" fill="{PAL[j % len(PAL)]}"><title>{esc(labels[i])} · {esc(snames[j])}: {_fmt(v)}</title></rect>')
    else:
        k = len(snames)
        gw = min(max(step * 0.74, 3), 70)
        bw = gw / k
        for i, row in enumerate(vals):
            gx = xs[i] - gw / 2
            for j, v in enumerate(row):
                y = sy(v)
                top, hg = (y, base - y) if v >= 0 else (base, y - base)
                s.add(f'<rect class="v-bar" x="{gx + j * bw:.1f}" y="{top:.1f}" width="{max(bw - 1.5, 1):.1f}" height="{max(hg,1):.1f}" rx="2" fill="{PAL[j % len(PAL)]}"><title>{esc(labels[i])} · {esc(snames[j])}: {_fmt(v)}</title></rect>')
    _legend(s, snames, ml)
    _xlabels(s, labels, xs, mb, xtitle=str(cfg.get("x", "")))
    s.add(f'<line x1="{ml}" y1="{base:.1f}" x2="{s.w - mr}" y2="{base:.1f}" stroke="{AXIS}"/>')
    return s.done()


def _xy(cfg, rows, kind: str) -> str:
    x, y, series = cfg.get("x", ""), cfg.get("y", ""), cfg.get("series") or ""
    if kind == "scatter" and not series:
        return _scatter_numeric(cfg, rows)
    groups: dict[str, dict[str, float]] = {}
    orders: dict[str, list[str]] = {}
    for r in rows:
        v = _num(r.get(y))
        if v is None:
            continue
        g = str(r.get(series, "")) if series else ""
        lb = str(r.get(x, ""))
        grp = groups.setdefault(g, {})
        if lb not in grp:
            orders.setdefault(g, []).append(lb)
            grp[lb] = 0.0
        grp[lb] += v
    groups = dict(list(groups.items())[:8])
    if not groups:
        return _empty()
    s = _S()
    allv = [v for g in groups.values() for v in g.values()]
    vmax, vmin = max(max(allv), 0), min(min(allv), 0)
    ml, mr, mt, mb = 64, 22, 30 if series else 22, 66
    pw, ph, sy = _frame(s, vmin, vmax, ml, mr, mt, mb, ytitle=str(y))
    base_labels = orders[max(groups, key=lambda g: len(groups[g]))][:240]
    n = len(base_labels)
    step = pw / max(n, 1)
    xs = [ml + step * (i + 0.5) for i in range(n)]
    for gi, (gname, grp) in enumerate(groups.items()):
        col = PAL[gi % len(PAL)]
        pts = [(i, grp[lb]) for i, lb in enumerate(base_labels) if lb in grp]
        cs = [f"{xs[i]:.1f},{sy(v):.1f}" for i, v in pts]
        if kind == "area" and cs:
            b = sy(max(vmin, 0))
            fill = "url(#varea)" if not series else f"{col}22"
            s.add(f'<polygon points="{xs[pts[0][0]]:.1f},{b:.1f} {" ".join(cs)} {xs[pts[-1][0]]:.1f},{b:.1f}" fill="{fill}"/>')
        if kind in ("line", "area") and len(cs) > 1:
            s.add(f'<polyline points="{" ".join(cs)}" fill="none" stroke="{col}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>')
        if n <= 60:
            for i, v in pts:
                s.add(f'<circle cx="{xs[i]:.1f}" cy="{sy(v):.1f}" r="{4 if kind == "scatter" else 3.2}" fill="{col}" stroke="#fff" stroke-width="1"><title>{esc(base_labels[i])}: {_fmt(v)}</title></circle>')
    if series:
        _legend(s, list(groups.keys()), ml)
    _xlabels(s, base_labels, xs, mb, xtitle=str(x))
    return s.done()


def _scatter_numeric(cfg, rows) -> str:
    """Scatter with a REAL numeric x-axis when x is numeric (e.g. qty vs price)."""
    x, y = cfg.get("x", ""), cfg.get("y", "")
    pts = []
    for r in rows[:2000]:
        xv, yv = _num(r.get(x)), _num(r.get(y))
        if xv is None or yv is None:
            continue
        pts.append((xv, yv))
    if not pts:
        # x isn't numeric — categorical scatter via the label pipeline
        return _cat_scatter(cfg, rows)
    s = _S()
    ml, mr, mt, mb = 64, 24, 20, 56
    yv = [p[1] for p in pts]
    pw, ph, sy = _frame(s, min(min(yv), 0), max(max(yv), 0), ml, mr, mt, mb, ytitle=str(y))
    xv = [p[0] for p in pts]
    xmin, xmax = min(xv), max(xv)
    xspan = (xmax - xmin) or 1
    sx = lambda v: ml + (v - xmin) / xspan * pw  # noqa: E731
    for t in range(5):
        gv = xmin + xspan * t / 4
        s.text(sx(gv), s.h - mb + 16, _fmt(gv), size=10.5)
    for px, py in pts:
        s.add(f'<circle cx="{sx(px):.1f}" cy="{sy(py):.1f}" r="3.5" fill="{PAL[0]}88" stroke="{PAL[0]}"><title>{_fmt(px)}, {_fmt(py)}</title></circle>')
    s.text(s.w / 2, s.h - 6, str(x)[:40], size=11.5, fill=TITLE, weight="600")
    return s.done()


def _cat_scatter(cfg, rows) -> str:
    pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=60, sort=False)
    if not pts:
        return _empty()
    s = _S()
    vals = [v for _, v in pts]
    ml, mr, mt, mb = 64, 22, 20, 66
    pw, ph, sy = _frame(s, min(min(vals), 0), max(max(vals), 0), ml, mr, mt, mb, ytitle=str(cfg.get("y", "")))
    n = len(pts)
    step = pw / n
    xs = [ml + step * (i + 0.5) for i in range(n)]
    for i, (lb, v) in enumerate(pts):
        s.add(f'<circle cx="{xs[i]:.1f}" cy="{sy(v):.1f}" r="4" fill="{PAL[0]}" stroke="#fff" stroke-width="1"><title>{esc(lb)}: {_fmt(v)}</title></circle>')
    _xlabels(s, [p[0] for p in pts], xs, mb, xtitle=str(cfg.get("x", "")))
    return s.done()


def _bubble(cfg, rows) -> str:
    x, y, size = cfg.get("x", ""), cfg.get("y", ""), cfg.get("size") or cfg.get("y", "")
    pts = []
    for r in rows[:400]:
        xv, yv, sv = _num(r.get(x)), _num(r.get(y)), _num(r.get(size))
        if yv is None:
            continue
        pts.append((xv, yv, abs(sv or 1), str(r.get(x, ""))))
    if not pts:
        return _empty()
    s = _S()
    numeric_x = all(p[0] is not None for p in pts)
    ml, mr, mt, mb = 64, 26, 20, 56
    yv = [p[1] for p in pts]
    pw, ph, sy = _frame(s, min(min(yv), 0), max(max(yv), 0), ml, mr, mt, mb, ytitle=str(y))
    if numeric_x:
        xv = [p[0] for p in pts]
        xmin, xmax = min(xv), max(xv)
        xspan = (xmax - xmin) or 1
        sx = lambda v: ml + (v - xmin) / xspan * pw  # noqa: E731
        for t in range(5):
            gv = xmin + xspan * t / 4
            s.text(sx(gv), s.h - mb + 16, _fmt(gv), size=10.5)
    else:
        sx = None
    smax = max(p[2] for p in pts) or 1
    for i, (px, py, ps, lb) in enumerate(pts):
        cx = sx(px) if sx else ml + pw * (i + 0.5) / len(pts)
        rr = 4 + 20 * math.sqrt(ps / smax)
        s.add(f'<circle cx="{cx:.1f}" cy="{sy(py):.1f}" r="{rr:.1f}" fill="{PAL[0]}55" stroke="{PAL[0]}" stroke-width="1.5"><title>{esc(lb)}: {_fmt(py)} (size {_fmt(ps)})</title></circle>')
    s.text(s.w / 2, s.h - 6, str(x)[:40], size=11.5, fill=TITLE, weight="600")
    return s.done()


def _pie(cfg, rows, donut: bool) -> str:
    pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=10, other=True)
    pts = [(lb, abs(v)) for lb, v in pts if v]
    if not pts:
        return _empty()
    s = _S(840, 400)
    total = sum(v for _, v in pts) or 1
    cx, cy, rr = s.w / 2 - 60, s.h / 2, min(s.w, s.h) / 2.55
    r0 = rr * 0.6 if donut else 0
    a0 = -math.pi / 2
    lx0 = cx + rr + 46
    for i, (lb, v) in enumerate(pts):
        frac = v / total
        a1 = a0 + frac * 2 * math.pi
        large = 1 if (a1 - a0) > math.pi else 0
        col = OTHER_COLOR if lb == "Other" else PAL[i % len(PAL)]
        x0o, y0o = cx + rr * math.cos(a0), cy + rr * math.sin(a0)
        x1o, y1o = cx + rr * math.cos(a1), cy + rr * math.sin(a1)
        if donut:
            x0i, y0i = cx + r0 * math.cos(a1), cy + r0 * math.sin(a1)
            x1i, y1i = cx + r0 * math.cos(a0), cy + r0 * math.sin(a0)
            d = (f"M{x0o:.1f},{y0o:.1f} A{rr},{rr} 0 {large} 1 {x1o:.1f},{y1o:.1f} "
                 f"L{x0i:.1f},{y0i:.1f} A{r0},{r0} 0 {large} 0 {x1i:.1f},{y1i:.1f} Z")
        else:
            d = f"M{cx},{cy} L{x0o:.1f},{y0o:.1f} A{rr},{rr} 0 {large} 1 {x1o:.1f},{y1o:.1f} Z" if frac < 0.999 else ""
        if frac >= 0.999:
            s.add(f'<circle class="v-slice" cx="{cx}" cy="{cy}" r="{rr}" fill="{col}"/>')
        else:
            s.add(f'<path class="v-slice" d="{d}" fill="{col}" stroke="#fff" stroke-width="2"><title>{esc(lb)}: {_fmt(v)} ({frac*100:.1f}%)</title></path>')
        # in-slice percentage for big slices
        mid = (a0 + a1) / 2
        if frac > 0.06:
            tr = (rr + r0) / 2 if donut else rr * 0.66
            s.text(cx + tr * math.cos(mid), cy + tr * math.sin(mid) + 4, f"{frac*100:.0f}%", size=12, fill="#fff", weight="700")
        a0 = a1
    # legend column on the right with values
    ly = cy - len(pts) * 11
    for i, (lb, v) in enumerate(pts):
        col = OTHER_COLOR if lb == "Other" else PAL[i % len(PAL)]
        yy = ly + i * 22
        s.add(f'<circle cx="{lx0}" cy="{yy - 4}" r="5.5" fill="{col}"/>')
        s.text(lx0 + 13, yy, f"{lb[:18]}", size=11.5, anchor="start", fill=TITLE, weight="500")
        s.text(lx0 + 13, yy + 0, "", size=10)
        s.text(s.w - 14, yy, f"{_fmt(v)} · {v/total*100:.1f}%", size=10.5, anchor="end")
    if donut:
        s.text(cx, cy - 4, _fmt(total), size=22, fill=TITLE, weight="700")
        s.text(cx, cy + 16, "total", size=11)
    return s.done()


def _heatmap(cfg, rows) -> str:
    x = cfg.get("x", "")
    yrow = cfg.get("series") or cfg.get("y2") or ""
    val = cfg.get("value") or cfg.get("y", "")
    if not yrow:
        return _empty("Heatmap needs X, a Series (row) column, and a Value.")
    xs: list[str] = []
    ys: list[str] = []
    grid: dict[tuple[str, str], float] = {}
    for r in rows:
        v = _num(r.get(val))
        if v is None:
            continue
        a, b = str(r.get(x, "")), str(r.get(yrow, ""))
        if a not in xs:
            if len(xs) >= 30:
                continue
            xs.append(a)
        if b not in ys:
            if len(ys) >= 18:
                continue
            ys.append(b)
        grid[(a, b)] = grid.get((a, b), 0) + v
    if not grid:
        return _empty()
    s = _S()
    ml, mr, mt, mb = 120, 24, 18, 84
    pw, ph = s.w - ml - mr, s.h - mt - mb
    cw, chh = pw / len(xs), ph / len(ys)
    vmax = max(grid.values())
    vmin = min(grid.values())
    span = (vmax - vmin) or 1

    def shade(v: float) -> str:
        t = (v - vmin) / span
        rch = int(247 - t * (247 - 109))
        g = int(245 - t * (245 - 40))
        bl = int(255 - t * (255 - 217))
        return f"rgb({rch},{g},{bl})"
    for yi, b in enumerate(ys):
        for xi, a in enumerate(xs):
            v = grid.get((a, b))
            fill = "#f7f7fb" if v is None else shade(v)
            s.add(f'<rect class="v-cellh" x="{ml + xi * cw:.1f}" y="{mt + yi * chh:.1f}" width="{max(cw - 1.5, 1):.1f}" height="{max(chh - 1.5, 1):.1f}" rx="2" fill="{fill}"><title>{esc(a)} × {esc(b)}: {_fmt(v) if v is not None else "—"}</title></rect>')
            if v is not None and cw > 46 and chh > 18:
                lum_dark = (v - vmin) / span > 0.55
                s.text(ml + xi * cw + cw / 2, mt + yi * chh + chh / 2 + 4, _fmt(v), size=10, fill="#fff" if lum_dark else "#555")
        s.text(ml - 6, mt + yi * chh + chh / 2 + 4, b[:18], size=10.5, anchor="end")
    for xi, a in enumerate(xs):
        if xi % max(1, len(xs) // 15) == 0:
            s.text(ml + xi * cw + cw / 2, s.h - mb + 15, a[:14], size=10, anchor="end", rot=-35)
    # color scale legend
    lw, lx, ly = 160, s.w - mr - 160, s.h - 22
    for i in range(40):
        s.add(f'<rect x="{lx + i * lw / 40:.1f}" y="{ly}" width="{lw / 40 + 0.5:.1f}" height="9" fill="{shade(vmin + span * i / 39)}"/>')
    s.text(lx - 6, ly + 8, _fmt(vmin), size=10, anchor="end")
    s.text(lx + lw + 6, ly + 8, _fmt(vmax), size=10, anchor="start")
    return s.done()


def _histogram(cfg, rows) -> str:
    y = cfg.get("y") or cfg.get("column") or cfg.get("x", "")
    vals = [v for v in (_num(r.get(y)) for r in rows) if v is not None]
    if not vals:
        return _empty()
    bins = max(2, min(80, int(cfg.get("bins", 20) or 20)))
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    counts = [0] * bins
    for v in vals:
        counts[min(bins - 1, int((v - lo) / span * bins))] += 1
    s = _S()
    ml, mr, mt, mb = 64, 20, 20, 52
    pw, ph, sy = _frame(s, 0, max(counts) or 1, ml, mr, mt, mb, ytitle="count")
    bw = pw / bins
    for i, cnt in enumerate(counts):
        y0 = sy(cnt)
        s.add(f'<rect class="v-bar" x="{ml + i * bw:.1f}" y="{y0:.1f}" width="{max(bw - 1.5, 1):.1f}" height="{max(sy(0) - y0, 0):.1f}" rx="2" fill="url(#vgrad)"><title>{_fmt(lo + span * i / bins)} – {_fmt(lo + span * (i + 1) / bins)}: {cnt}</title></rect>')
    for t in range(6):
        s.text(ml + pw * t / 5, s.h - mb + 16, _fmt(lo + span * t / 5), size=10.5)
    s.text(s.w / 2, s.h - 6, str(y)[:40], size=11.5, fill=TITLE, weight="600")
    return s.done()


def _boxplot(cfg, rows) -> str:
    x, y = cfg.get("x", ""), cfg.get("y", "")
    groups: dict[str, list[float]] = {}
    for r in rows:
        v = _num(r.get(y))
        if v is None:
            continue
        g = str(r.get(x, ""))
        if g not in groups and len(groups) >= 16:
            continue
        groups.setdefault(g, []).append(v)
    groups = {k: v for k, v in groups.items() if v}
    if not groups:
        return _empty()

    def q(sv: list[float], p: float) -> float:
        i = (len(sv) - 1) * p
        lo_i, hi_i = int(math.floor(i)), int(math.ceil(i))
        return sv[lo_i] + (sv[hi_i] - sv[lo_i]) * (i - lo_i)
    stats = {}
    for g, v in groups.items():
        sv = sorted(v)
        stats[g] = (sv[0], q(sv, 0.25), q(sv, 0.5), q(sv, 0.75), sv[-1])
    order = sorted(stats, key=lambda g: -stats[g][2])
    s = _S()
    allv = [x_ for st in stats.values() for x_ in (st[0], st[4])]
    ml, mr, mt, mb = 64, 20, 20, 66
    pw, ph, sy = _frame(s, min(allv), max(allv), ml, mr, mt, mb, ytitle=str(y))
    n = len(order)
    step = pw / n
    bw = min(max(step * 0.46, 8), 56)
    xs = [ml + step * (i + 0.5) for i in range(n)]
    for i, g in enumerate(order):
        mn, q1, med, q3, mx = stats[g]
        cx = xs[i]
        s.add(f'<line x1="{cx:.1f}" y1="{sy(mx):.1f}" x2="{cx:.1f}" y2="{sy(mn):.1f}" stroke="{AXIS}" stroke-width="1.4"/>')
        for w_ in (mn, mx):
            s.add(f'<line x1="{cx - bw / 3:.1f}" y1="{sy(w_):.1f}" x2="{cx + bw / 3:.1f}" y2="{sy(w_):.1f}" stroke="{AXIS}" stroke-width="1.4"/>')
        s.add(f'<rect class="v-box" x="{cx - bw / 2:.1f}" y="{sy(q3):.1f}" width="{bw:.1f}" height="{max(sy(q1) - sy(q3), 1):.1f}" rx="3" fill="{PAL[0]}22" stroke="{PAL[0]}" stroke-width="1.6"><title>{esc(g)}: min {_fmt(mn)} · Q1 {_fmt(q1)} · med {_fmt(med)} · Q3 {_fmt(q3)} · max {_fmt(mx)}</title></rect>')
        s.add(f'<line class="v-med" x1="{cx - bw / 2:.1f}" y1="{sy(med):.1f}" x2="{cx + bw / 2:.1f}" y2="{sy(med):.1f}" stroke="{PAL[0]}" stroke-width="3"/>')
    _xlabels(s, order, xs, mb, xtitle=str(x))
    return s.done()


def _candles(cfg, rows) -> str:
    x = cfg.get("x", "")
    o, h, lo_c, c_ = cfg.get("open"), cfg.get("high"), cfg.get("low"), cfg.get("close")
    pts = []
    if o and h and lo_c and c_:
        for r in rows[:120]:
            vo, vh, vl, vc = _num(r.get(o)), _num(r.get(h)), _num(r.get(lo_c)), _num(r.get(c_))
            if None in (vo, vh, vl, vc):
                continue
            pts.append((str(r.get(x, "")), vo, vh, vl, vc))
    else:
        # AUTO-OHLC: derive open/high/low/close of y per x group (first-seen order)
        y = cfg.get("y", "")
        acc: dict[str, list[float]] = {}
        order: list[str] = []
        for r in rows:
            v = _num(r.get(y))
            if v is None:
                continue
            lb = str(r.get(x, ""))
            if lb not in acc:
                if len(order) >= 80:
                    continue
                acc[lb] = []
                order.append(lb)
            acc[lb].append(v)
        pts = [(lb, acc[lb][0], max(acc[lb]), min(acc[lb]), acc[lb][-1]) for lb in order if acc[lb]]
    if not pts:
        return _empty("Candlestick needs open/high/low/close columns, or X + Y to auto-derive them.")
    s = _S()
    allv = [v for p in pts for v in p[1:]]
    ml, mr, mt, mb = 64, 20, 20, 66
    pw, ph, sy = _frame(s, min(allv), max(allv), ml, mr, mt, mb, ytitle=str(cfg.get("y") or "price"))
    n = len(pts)
    step = pw / n
    bw = min(max(step * 0.55, 3), 22)
    xs = [ml + step * (i + 0.5) for i in range(n)]
    for i, (lb, vo, vh, vl, vc) in enumerate(pts):
        col = UP if vc >= vo else DOWN
        cx = xs[i]
        s.add(f'<line class="v-wick" x1="{cx:.1f}" y1="{sy(vh):.1f}" x2="{cx:.1f}" y2="{sy(vl):.1f}" stroke="{col}" stroke-width="1.5"/>')
        top, bot = max(vo, vc), min(vo, vc)
        s.add(f'<rect class="v-candle" x="{cx - bw / 2:.1f}" y="{sy(top):.1f}" width="{bw:.1f}" height="{max(sy(bot) - sy(top), 2):.1f}" rx="2" fill="{col}"><title>{esc(lb)} — O {_fmt(vo)} · H {_fmt(vh)} · L {_fmt(vl)} · C {_fmt(vc)}</title></rect>')
    _xlabels(s, [p[0] for p in pts], xs, mb, xtitle=str(x))
    return s.done()


def _waterfall(cfg, rows) -> str:
    pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=24, sort=False)
    if not pts:
        return _empty()
    s = _S()
    acc = 0.0
    levels = []
    for lb, v in pts:
        levels.append((lb, acc, acc + v, v))
        acc += v
    allv = [lv for _, a, b, _ in levels for lv in (a, b)] + [0]
    ml, mr, mt, mb = 64, 20, 26, 66
    pw, ph, sy = _frame(s, min(allv), max(allv), ml, mr, mt, mb, ytitle=str(cfg.get("y", "")))
    n = len(levels) + 1
    step = pw / n
    bw = min(max(step * 0.6, 3), 56)
    xs = [ml + step * (i + 0.5) for i in range(n)]
    for i, (lb, a, b, v) in enumerate(levels):
        col = UP if v >= 0 else DOWN
        y0, y1 = sy(max(a, b)), sy(min(a, b))
        s.add(f'<rect class="v-bar" x="{xs[i] - bw / 2:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{max(y1 - y0, 2):.1f}" rx="3" fill="{col}"><title>{esc(lb)}: {_fmt(v)} (running {_fmt(b)})</title></rect>')
        if n <= 16:
            s.text(xs[i], y0 - 6, ("+" if v >= 0 else "") + _fmt(v), size=10, fill=col, weight="700")
        if i < len(levels) - 1:
            s.add(f'<line x1="{xs[i] + bw / 2:.1f}" y1="{sy(b):.1f}" x2="{xs[i + 1] - bw / 2:.1f}" y2="{sy(b):.1f}" stroke="{AXIS}" stroke-dasharray="3,3"/>')
    tot_top = sy(max(acc, 0))
    s.add(f'<rect class="v-bar" x="{xs[-1] - bw / 2:.1f}" y="{tot_top:.1f}" width="{bw:.1f}" height="{max(abs(sy(0) - sy(acc)), 2):.1f}" rx="3" fill="url(#vgrad)"><title>Total: {_fmt(acc)}</title></rect>')
    if n <= 16:
        s.text(xs[-1], tot_top - 6, _fmt(acc), size=10.5, fill=TITLE, weight="700")
    _xlabels(s, [p[0] for p in pts] + ["Total"], xs, mb, xtitle=str(cfg.get("x", "")))
    return s.done()


def _funnel(cfg, rows) -> str:
    """Product-grade funnel: rounded stage bars centered on a spine, soft tapered
    connectors showing the drop, left label rail, in-bar values, right rail with
    retention %% vs top and step-to-step drop."""
    pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=7, other=True)
    pts = [(lb, abs(v)) for lb, v in pts if v]
    if not pts:
        return _empty()
    s = _S(840, 410)
    n = len(pts)
    mt, mb = 24, 16
    ph = s.h - mt - mb
    row_h = ph / n
    bar_h = min(row_h * 0.58, 46)
    vmax = pts[0][1] or 1
    lx = 178                      # left label rail edge
    rx = s.w - 148                # right stats rail start
    cx = (lx + rx) / 2
    maxw = rx - lx - 24
    prev = None
    for i, (lb, v) in enumerate(pts):
        w = max(maxw * (v / vmax), 46)
        y = mt + i * row_h + (row_h - bar_h) / 2
        col = OTHER_COLOR if lb == "Other" else PAL[i % len(PAL)]
        if prev is not None:
            pw_, py_ = prev
            s.add(f'<polygon points="{cx - pw_ / 2:.1f},{py_:.1f} {cx + pw_ / 2:.1f},{py_:.1f} '
                  f'{cx + w / 2:.1f},{y:.1f} {cx - w / 2:.1f},{y:.1f}" fill="{col}" opacity="0.16"/>')
        s.add(f'<rect class="v-fun" x="{cx - w / 2:.1f}" y="{y:.1f}" width="{w:.1f}" height="{bar_h:.1f}" rx="10" '
              f'fill="{col}"><title>{esc(lb)}: {_fmt(v)} ({v / vmax * 100:.1f}% of {esc(pts[0][0])})</title></rect>')
        s.text(cx, y + bar_h / 2 + 4.5, _fmt(v), size=13.5, fill="#fff", weight="700")
        s.text(lx - 14, y + bar_h / 2 + 4, lb[:22], size=12, anchor="end", fill=TITLE, weight="600")
        s.text(rx + 18, y + bar_h / 2 - 2, f"{v / vmax * 100:.1f}%", size=13, anchor="start", fill=TITLE, weight="700")
        if i > 0 and pts[i - 1][1]:
            drop = (1 - v / pts[i - 1][1]) * 100
            s.text(rx + 18, y + bar_h / 2 + 13, f"▾ {drop:.0f}% drop", size=10, anchor="start",
                   fill=DOWN if drop > 0 else TXT)
        else:
            s.text(rx + 18, y + bar_h / 2 + 13, "baseline", size=10, anchor="start")
        prev = (w, y + bar_h)
    return s.done()


def _pareto(cfg, rows) -> str:
    pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=30)
    pts = [(lb, abs(v)) for lb, v in pts]
    if not pts:
        return _empty()
    s = _S()
    total = sum(v for _, v in pts) or 1
    ml, mr, mt, mb = 64, 50, 22, 66
    pw, ph, sy = _frame(s, 0, max(v for _, v in pts), ml, mr, mt, mb, ytitle=str(cfg.get("y", "")))
    n = len(pts)
    step = pw / n
    bw = min(max(step * 0.64, 3), 48)
    xs = [ml + step * (i + 0.5) for i in range(n)]
    acc = 0.0
    line = []
    for i, (lb, v) in enumerate(pts):
        y0 = sy(v)
        s.add(f'<rect class="v-bar" x="{xs[i] - bw / 2:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{max(sy(0) - y0, 1):.1f}" rx="3" fill="url(#vgrad)"><title>{esc(lb)}: {_fmt(v)}</title></rect>')
        acc += v
        cy = mt + ph - (acc / total) * ph
        line.append((xs[i], cy, acc / total))
    s.add(f'<polyline class="v-pline" points="{" ".join(f"{a:.1f},{b:.1f}" for a, b, _ in line)}" fill="none" stroke="{PAL[2]}" stroke-width="2.5" stroke-linejoin="round"/>')
    for a, b, fr in line:
        s.add(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="3.2" fill="{PAL[2]}" stroke="#fff"><title>cumulative {fr*100:.1f}%</title></circle>')
    for t in range(5):
        s.text(s.w - mr + 8, mt + ph - ph * t / 4 + 4, f"{t * 25}%", size=10.5, anchor="start", fill=PAL[2])
    _xlabels(s, [p[0] for p in pts], xs, mb, xtitle=str(cfg.get("x", "")))
    return s.done()


def _radar(cfg, rows) -> str:
    series = cfg.get("series") or ""
    if series:
        labels, snames, vals = _series_pivot(rows, cfg.get("x", ""), cfg.get("y", ""), series, cap=12)
        data = {snames[j]: [vals[i][j] for i in range(len(labels))] for j in range(len(snames))}
    else:
        pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=12)
        labels = [p[0] for p in pts]
        data = {"": [p[1] for p in pts]}
    if len(labels) < 3:
        return _empty("Radar needs at least 3 categories.")
    s = _S(840, 400)
    cx, cy, rr = s.w / 2, s.h / 2 + 8, min(s.w, s.h) / 2.75
    n = len(labels)
    vmax = max(max(v) for v in data.values()) or 1
    ang = lambda i: -math.pi / 2 + 2 * math.pi * i / n  # noqa: E731
    for ring in (0.25, 0.5, 0.75, 1.0):
        ring_pts = " ".join(f"{cx + rr * ring * math.cos(ang(i)):.1f},{cy + rr * ring * math.sin(ang(i)):.1f}" for i in range(n))
        s.add(f'<polygon points="{ring_pts}" fill="none" stroke="{GRID}" stroke-width="1.2"/>')
    for i in range(n):
        s.add(f'<line x1="{cx}" y1="{cy}" x2="{cx + rr * math.cos(ang(i)):.1f}" y2="{cy + rr * math.sin(ang(i)):.1f}" stroke="{GRID}"/>')
        lx, ly = cx + (rr + 16) * math.cos(ang(i)), cy + (rr + 16) * math.sin(ang(i))
        s.text(lx, ly + 4, labels[i][:14], size=11, fill=TITLE, weight="500")
    for gi, (gname, v) in enumerate(list(data.items())[:6]):
        poly = " ".join(f"{cx + rr * (max(v[i], 0) / vmax) * math.cos(ang(i)):.1f},{cy + rr * (max(v[i], 0) / vmax) * math.sin(ang(i)):.1f}" for i in range(n))
        col = PAL[gi % len(PAL)]
        s.add(f'<polygon class="v-radar" points="{poly}" fill="{col}2e" stroke="{col}" stroke-width="2.2" stroke-linejoin="round"><title>{esc(gname)}</title></polygon>')
        for i in range(n):
            px = cx + rr * (max(v[i], 0) / vmax) * math.cos(ang(i))
            py = cy + rr * (max(v[i], 0) / vmax) * math.sin(ang(i))
            s.add(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3" fill="{col}" stroke="#fff"><title>{esc(labels[i])}: {_fmt(v[i])}</title></circle>')
    if series:
        _legend(s, list(data.keys()), 22)
    return s.done()


def _polar(cfg, rows) -> str:
    pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=16, other=True)
    if not pts:
        return _empty()
    s = _S(840, 400)
    cx, cy, rr = s.w / 2, s.h / 2 + 6, min(s.w, s.h) / 2.65
    vmax = max(abs(v) for _, v in pts) or 1
    n = len(pts)
    for ring in (0.33, 0.66, 1.0):
        s.add(f'<circle cx="{cx}" cy="{cy}" r="{rr * ring:.1f}" fill="none" stroke="{GRID}"/>')
    for i, (lb, v) in enumerate(pts):
        a0 = -math.pi / 2 + 2 * math.pi * i / n + 0.02
        a1 = -math.pi / 2 + 2 * math.pi * (i + 0.94) / n
        rv = max(rr * abs(v) / vmax, 6)
        x0, y0 = cx + rv * math.cos(a0), cy + rv * math.sin(a0)
        x1, y1 = cx + rv * math.cos(a1), cy + rv * math.sin(a1)
        large = 1 if (a1 - a0) > math.pi else 0
        col = OTHER_COLOR if lb == "Other" else PAL[i % len(PAL)]
        s.add(f'<path class="v-polar" d="M{cx},{cy} L{x0:.1f},{y0:.1f} A{rv:.1f},{rv:.1f} 0 {large} 1 {x1:.1f},{y1:.1f} Z" fill="{col}" opacity="0.92" stroke="#fff"><title>{esc(lb)}: {_fmt(v)}</title></path>')
        mid = (a0 + a1) / 2
        s.text(cx + (rr + 14) * math.cos(mid), cy + (rr + 14) * math.sin(mid) + 3, lb[:12], size=10.5)
    return s.done()


def _tornado(cfg, rows) -> str:
    x, y, y2 = cfg.get("x", ""), cfg.get("y", ""), cfg.get("y2") or ""
    if not y2:
        return _empty("Tornado needs Y (left side) and Y2 (right side) columns.")
    la = _agg(rows, x, y, cap=999, sort=False)
    lb_ = _agg(rows, x, y2, cap=999, sort=False)
    da = dict(la)
    db = dict(lb_)
    keys = sorted(set(da) | set(db), key=lambda k: -(abs(da.get(k, 0)) + abs(db.get(k, 0))))[:20]
    pts = [(k, abs(da.get(k, 0)), abs(db.get(k, 0))) for k in keys]
    if not pts:
        return _empty()
    s = _S()
    ml, mr, mt, mb = 150, 28, 30, 30
    pw, ph = s.w - ml - mr, s.h - mt - mb
    vmax = max(max(a, b) for _, a, b in pts) or 1
    cx = ml + pw / 2
    n = len(pts)
    step = ph / n
    bh = min(max(step * 0.64, 3), 26)
    half = pw / 2 - 10
    for i, (lb, a, b) in enumerate(pts):
        yy = mt + step * i + (step - bh) / 2
        wa, wb = half * a / vmax, half * b / vmax
        s.add(f'<rect class="v-tl" x="{cx - wa:.1f}" y="{yy:.1f}" width="{max(wa,1):.1f}" height="{bh:.1f}" rx="3" fill="{PAL[0]}"><title>{esc(lb)} · {esc(y)}: {_fmt(a)}</title></rect>')
        s.add(f'<rect class="v-tr" x="{cx:.1f}" y="{yy:.1f}" width="{max(wb,1):.1f}" height="{bh:.1f}" rx="3" fill="{PAL[1]}"><title>{esc(lb)} · {esc(y2)}: {_fmt(b)}</title></rect>')
        s.text(ml - 8, yy + bh / 2 + 4, lb[:22], size=11, anchor="end")
        if n <= 14:
            s.text(cx - wa - 6, yy + bh / 2 + 4, _fmt(a), size=9.5, anchor="end", fill=PAL[0], weight="600")
            s.text(cx + wb + 6, yy + bh / 2 + 4, _fmt(b), size=9.5, anchor="start", fill=PAL[1], weight="600")
    s.add(f'<line x1="{cx}" y1="{mt}" x2="{cx}" y2="{s.h - mb}" stroke="{AXIS}"/>')
    _legend(s, [str(y), str(y2)], ml)
    return s.done()


def _combo(cfg, rows) -> str:
    x, y, y2 = cfg.get("x", ""), cfg.get("y", ""), cfg.get("y2") or ""
    if not y2:
        return _empty("Combo needs Y (bars) and Y2 (line) columns.")
    la = _agg(rows, x, y, cap=40, sort=False)
    db = dict(_agg(rows, x, y2, cap=999, sort=False))
    pts = [(lb, v, db.get(lb, 0)) for lb, v in la]
    if not pts:
        return _empty()
    s = _S()
    ml, mr, mt, mb = 64, 56, 30, 66
    av = [p[1] for p in pts]
    pw, ph, sy = _frame(s, min(min(av), 0), max(max(av), 0), ml, mr, mt, mb, ytitle=str(y))
    bv = [p[2] for p in pts]
    bmin, bmax = min(min(bv), 0), max(max(bv), 0)
    bspan = (bmax - bmin) or 1
    bspan *= 1.06
    sy2 = lambda v: mt + ph - (v - bmin) / bspan * ph  # noqa: E731
    n = len(pts)
    step = pw / n
    bw = min(max(step * 0.56, 3), 46)
    xs = [ml + step * (i + 0.5) for i in range(n)]
    base = sy(0)
    for i, (lb, a, _) in enumerate(pts):
        yv = sy(a)
        top, hg = (yv, base - yv) if a >= 0 else (base, yv - base)
        s.add(f'<rect class="v-bar" x="{xs[i] - bw / 2:.1f}" y="{top:.1f}" width="{bw:.1f}" height="{max(hg,1):.1f}" rx="3" fill="url(#vgrad)"><title>{esc(lb)} · {esc(y)}: {_fmt(a)}</title></rect>')
    line = " ".join(f"{xs[i]:.1f},{sy2(p[2]):.1f}" for i, p in enumerate(pts))
    s.add(f'<polyline class="v-pline" points="{line}" fill="none" stroke="{PAL[2]}" stroke-width="2.6" stroke-linejoin="round"/>')
    for i, p in enumerate(pts):
        s.add(f'<circle cx="{xs[i]:.1f}" cy="{sy2(p[2]):.1f}" r="3.4" fill="{PAL[2]}" stroke="#fff"><title>{esc(p[0])} · {esc(y2)}: {_fmt(p[2])}</title></circle>')
    for t in range(5):
        s.text(s.w - mr + 8, mt + ph - ph * t / 4 + 4, _fmt(bmin + bspan * t / 4), size=10.5, anchor="start", fill=PAL[2])
    _legend(s, [f"{y} (bars)", f"{y2} (line)"], ml)
    _xlabels(s, [p[0] for p in pts], xs, mb, xtitle=str(x))
    return s.done()


def _gauge(cfg, rows) -> str:
    y = cfg.get("y") or cfg.get("x", "")
    v = None
    for r in rows:
        v = _num(r.get(y))
        if v is not None:
            break
    if v is None:
        return _empty()
    goal = _num(cfg.get("goal")) or max(abs(v) * 1.25, 1)
    frac = max(0.0, min(1.0, v / goal))
    s = _S(840, 360)
    cx, cy, rr = s.w / 2, s.h * 0.8, min(s.w, s.h * 1.5) / 2.7

    def arc(f0: float, f1: float, color: str, width: int) -> str:
        a0, a1 = math.pi * (1 + f0), math.pi * (1 + f1)
        x0, y0 = cx + rr * math.cos(a0), cy + rr * math.sin(a0)
        x1, y1 = cx + rr * math.cos(a1), cy + rr * math.sin(a1)
        large = 1 if (a1 - a0) > math.pi else 0
        return f'<path d="M{x0:.1f},{y0:.1f} A{rr},{rr} 0 {large} 1 {x1:.1f},{y1:.1f}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round"/>'
    s.add(arc(0, 1, "#ece9f8", 30))
    s.add(arc(0, max(frac, 0.005), PAL[0], 30))
    for t in (0, 0.25, 0.5, 0.75, 1.0):
        a = math.pi * (1 + t)
        tx, ty = cx + (rr + 28) * math.cos(a), cy + (rr + 28) * math.sin(a)
        s.text(tx, ty + 4, _fmt(goal * t), size=10.5)
    s.text(cx, cy - 22, _fmt(v), size=40, fill=TITLE, weight="700")
    s.text(cx, cy + 6, f"of {_fmt(goal)} goal  ·  {frac*100:.0f}%", size=13)
    return s.done()


def _treemap(cfg, rows) -> str:
    pts = _agg(rows, cfg.get("x", ""), cfg.get("y", ""), cap=24, other=True)
    pts = [(l_, abs(v)) for l_, v in pts if v]
    if not pts:
        return _empty()
    s = _S(840, 400)
    total = sum(v for _, v in pts) or 1
    rects: list[tuple[float, float, float, float, str, float]] = []

    def slice_(items, x, y, w, h, horiz):
        if not items:
            return
        if len(items) == 1:
            rects.append((x, y, w, h, items[0][0], items[0][1]))
            return
        tot = sum(v for _, v in items) or 1
        acc = 0.0
        half = []
        for it in items:
            half.append(it)
            acc += it[1]
            if acc >= tot / 2:
                break
        rest = items[len(half):]
        if not rest:
            rest = [half.pop()]
        f = (sum(v for _, v in half) / tot) if tot else 0.5
        f = min(max(f, 0.15), 0.85)
        if horiz:
            slice_(half, x, y, w * f, h, not horiz)
            slice_(rest, x + w * f, y, w * (1 - f), h, not horiz)
        else:
            slice_(half, x, y, w, h * f, not horiz)
            slice_(rest, x, y + h * f, w, h * (1 - f), not horiz)
    slice_(pts, 4, 4, s.w - 8, s.h - 8, True)
    for i, (x, y, w, h, lb, v) in enumerate(rects):
        col = OTHER_COLOR if lb == "Other" else PAL[i % len(PAL)]
        s.add(f'<rect class="v-tree" x="{x:.1f}" y="{y:.1f}" width="{max(w - 3, 1):.1f}" height="{max(h - 3, 1):.1f}" rx="5" fill="{col}" opacity="0.94"><title>{esc(lb)}: {_fmt(v)} ({v/total*100:.1f}%)</title></rect>')
        if w > 84 and h > 40:
            s.text(x + 10, y + 20, lb[:int(w / 8)], size=12, fill="#fff", anchor="start", weight="700")
            s.text(x + 10, y + 36, f"{_fmt(v)} · {v/total*100:.1f}%", size=10.5, fill="#ffffffcc", anchor="start")
        elif w > 46 and h > 20:
            s.text(x + w / 2, y + h / 2 + 4, lb[:10], size=10, fill="#fff", weight="600")
    return s.done()


CHART_TYPES = ["bar", "barh", "groupbar", "stackedbar", "line", "area", "scatter", "bubble",
               "pie", "donut", "heatmap", "histogram", "boxplot", "candlestick", "waterfall",
               "funnel", "pareto", "radar", "polar", "tornado", "combo", "gauge", "treemap"]


def svg_chart(cfg: dict, rows: list[dict]) -> str:
    """Render any of the 23 chart types to a self-contained, designed SVG."""
    kind = str(cfg.get("type", "bar"))
    try:
        if kind == "bar":
            return _bar_multi(cfg, rows, stacked=False) if cfg.get("series") else _bars(cfg, rows)
        if kind == "barh":
            return _bars(cfg, rows, horizontal=True)
        if kind == "groupbar":
            return _bar_multi(cfg, rows, stacked=False)
        if kind == "stackedbar":
            return _bar_multi(cfg, rows, stacked=True)
        if kind in ("line", "area", "scatter"):
            return _xy(cfg, rows, kind)
        if kind == "bubble":
            return _bubble(cfg, rows)
        if kind == "pie":
            return _pie(cfg, rows, donut=False)
        if kind == "donut":
            return _pie(cfg, rows, donut=True)
        if kind == "heatmap":
            return _heatmap(cfg, rows)
        if kind == "histogram":
            return _histogram(cfg, rows)
        if kind == "boxplot":
            return _boxplot(cfg, rows)
        if kind == "candlestick":
            return _candles(cfg, rows)
        if kind == "waterfall":
            return _waterfall(cfg, rows)
        if kind == "funnel":
            return _funnel(cfg, rows)
        if kind == "pareto":
            return _pareto(cfg, rows)
        if kind == "radar":
            return _radar(cfg, rows)
        if kind == "polar":
            return _polar(cfg, rows)
        if kind == "tornado":
            return _tornado(cfg, rows)
        if kind == "combo":
            return _combo(cfg, rows)
        if kind == "gauge":
            return _gauge(cfg, rows)
        if kind == "treemap":
            return _treemap(cfg, rows)
        return _bars(cfg, rows)
    except Exception as e:  # noqa: BLE001 — a chart must never crash a report
        return _empty(f"Chart error: {e}")
