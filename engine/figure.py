"""Render a portable signal figure from a numerical plot specification."""

from datetime import datetime
from io import BytesIO
from math import isfinite
from re import fullmatch
from threading import Lock


LOCK = Lock()
TYPES = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}
STYLES = ("-", "--", ":", "-.")


def validate(spec):
    kind = spec["format"]
    width = {"single": 3.5, "double": 7.5}[spec["width"]]
    if kind not in TYPES:
        raise ValueError("figure format must be PNG, SVG, or PDF")
    if spec.get("time_axis", "utc") not in ("utc", "elapsed"):
        raise ValueError("figure time axis must be UTC or elapsed")
    times = tuple(datetime.fromisoformat(value) for value in spec["times"])
    if not 1 <= len(times) <= 10_000 or any(t.utcoffset() is None for t in times):
        raise ValueError("figure needs 1 to 10,000 timezone-aware timestamps")
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("figure timestamps must increase")
    outages = spec["outages"]
    panels = spec["panels"]
    if len(outages) != len(times) or any(type(value) is not bool for value in outages):
        raise ValueError("gateway status must align with figure time")
    if not 1 <= len(panels) <= 6 or sum(len(panel["lines"]) for panel in panels) > 18:
        raise ValueError("figure supports up to six panels and eighteen curves")
    for panel in panels:
        if not isinstance(panel["unit"], str) or len(panel["unit"]) > 32 or not panel["lines"]:
            raise ValueError("each panel needs curves and an axis unit")
        for curve in panel["lines"]:
            if (not isinstance(curve["label"], str) or not 1 <= len(curve["label"]) <= 160
                    or not fullmatch(r"#[a-fA-F0-9]{6}", curve["color"])
                    or type(curve["style"]) is not int or not 0 <= curve["style"] < len(STYLES)):
                raise ValueError("invalid curve label or style")
            if len(curve["values"]) != len(times) or any(
                value is not None and (type(value) not in (int, float) or not isfinite(value))
                for value in curve["values"]
            ):
                raise ValueError("curve must provide a finite value or gap at each timestamp")
    return kind, width, times, outages, panels


def render(spec):
    kind, width, times, outages, panels = validate(spec)
    import matplotlib as mpl
    from matplotlib import dates, font_manager, ticker
    from matplotlib.figure import Figure
    from textwrap import fill

    with LOCK, mpl.rc_context({
        "font.size": 7, "font.family": "serif",
        "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
        "text.parse_math": False, "svg.fonttype": "path", "pdf.fonttype": 42,
        "axes.linewidth": .55, "savefig.dpi": 300,
    }):
        installed = {item.name for item in font_manager.fontManager.ttflist}
        face = next(name for name in mpl.rcParams["font.serif"] if name in installed)
        mpl.rcParams["font.serif"] = [face]
        font = font_manager.FontProperties(family=face)
        elapsed = spec.get("time_axis") == "elapsed"
        x = tuple((time - times[0]).total_seconds() for time in times) if elapsed else times
        figure = Figure(figsize=(width, 1.65 * len(panels) + .32), layout="constrained")
        axes = figure.subplots(len(panels), 1, sharex=True, squeeze=False).ravel()
        default_step = x[-1] - x[-2] if len(x) > 1 else None
        keys = [tuple((curve["label"], curve["color"], curve["style"]) for curve in panel["lines"])
                for panel in panels]
        shared_legend = all(key == keys[0] for key in keys)
        for index, (axis, panel) in enumerate(zip(axes, panels, strict=True)):
            for curve in panel["lines"]:
                label = fill(curve["label"], width=33 if width == 3.5 else 44)
                axis.plot(x, curve["values"], label=label, color=curve["color"],
                          linestyle=STYLES[curve["style"]], linewidth=1,
                          marker="o" if len(times) <= 4 else None, markersize=2)
            for i, offline in enumerate(outages):
                if offline and default_step is not None:
                    end = x[i+1] if i+1 < len(x) else x[i] + default_step
                    axis.axvspan(x[i], end, color="0.88", lw=0, zorder=0)
            axis.set_ylabel(panel["unit"])
            if len(panels) > 1:
                axis.set_title(f"({chr(97 + index)})  {panel['unit']}", loc="left")
            axis.grid(axis="y", color="0.86", linewidth=.4)
            if index == 0 or not shared_legend:
                axis.legend(loc="lower center", bbox_to_anchor=(.5, 1), frameon=False,
                            ncols=min(len(panel["lines"]), 2 if width == 3.5 else 4), prop=font,
                            handlelength=2, columnspacing=.7)
        if elapsed:
            axes[-1].xaxis.set_major_locator(ticker.MaxNLocator(6))
            axes[-1].set_xlabel("Elapsed time (s)")
        else:
            locator = dates.AutoDateLocator(minticks=3, maxticks=5 if width == 3.5 else 8)
            axes[-1].xaxis.set_major_locator(locator)
            axes[-1].xaxis.set_major_formatter(dates.ConciseDateFormatter(locator))
            axes[-1].set_xlabel("Interval start (UTC)")
        result = BytesIO()
        figure.savefig(result, format=kind, dpi=300)
    return TYPES[kind], result.getvalue()
