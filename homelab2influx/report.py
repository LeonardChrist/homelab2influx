"""Monthly report: per-metric summary, alert events and graphs."""
import datetime as dt
import html
import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def _png(fig):
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=110, bbox_inches="tight")
    plt.close(fig)
    return b.getvalue()


def _graphs(series):
    """series: {name: (unit, [(ts, num), ...])}. Returns [(cid, png)]."""
    out = []
    for name, (unit, pts) in sorted(series.items()):
        if not pts:
            continue
        xs = [dt.datetime.fromtimestamp(t) for t, _ in pts]
        ys = [v for _, v in pts]
        fig, ax = plt.subplots(figsize=(9, 2))
        ax.plot(xs, ys, lw=0.8)
        ax.set_title(name + (f" ({unit})" if unit else ""))
        ax.grid(alpha=0.3)
        out.append((name.replace(" ", "_"), _png(fig)))
    return out


def render(store, period_label, t0, t1):
    """Returns (title, text, html, images)."""
    rows = store.range(t0, t1)
    events = store.events_range(t0, t1)

    items = []
    series = {}
    for name, samples in sorted(rows.items()):
        nums = [(ts, v) for ts, v, s in samples if v is not None]
        strs = [s for _, _, s in samples if s is not None]
        last = samples[-1]
        lastv = last[1] if last[1] is not None else last[2]
        if nums:
            vals = [v for _, v in nums]
            series[name] = ("", nums)
            items.append((name, f"min {min(vals):.3g} / avg {sum(vals)/len(vals):.3g} / "
                                f"max {max(vals):.3g} / last {vals[-1]:.3g} "
                                f"({len(nums)} samples)"))
        elif strs:
            distinct = sorted(set(strs))
            items.append((name, f"last: {lastv} ({len(distinct)} distinct: "
                                f"{', '.join(distinct[:5])})"))
        else:
            items.append((name, "no data"))

    if events:
        ev_lines = [f"{dt.datetime.fromtimestamp(ts):%Y-%m-%d %H:%M} {n}: {o} -> {nw} "
                    f"(value {v})" for ts, n, o, nw, v in events]
    else:
        ev_lines = ["no state changes in this period"]

    title = f"Monthly homelab report {period_label}"
    text = title + "\n\n" + "\n".join(f"{k}: {v}" for k, v in items) + \
        "\n\nAlert events:\n- " + "\n- ".join(ev_lines)

    trs = "".join(f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(str(v))}</td></tr>"
                  for k, v in items)
    evs = "".join(f"<li>{html.escape(e)}</li>" for e in ev_lines)
    imgs = _graphs(series)
    body = (f"<html><body style='font-family:sans-serif'>"
            f"<h2>{html.escape(title)}</h2>"
            f"<table cellpadding=4>{trs}</table>"
            f"<h3>Alert events</h3><ul>{evs}</ul>"
            + "".join(f"<p><img src='cid:{c}' alt='{c}'></p>" for c, _ in imgs) +
            "<p style='color:#777;font-size:small'>homelab2influx</p></body></html>")
    return title, text, body, imgs
