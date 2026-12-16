#!/usr/bin/env python
"""Chart and tabulate the results of tools/benchmark_sweep.py.

Reads docs/benchmark.json, writes docs/benchmark.svg, and prints the
markdown table used in the README's Performance section.

Needs matplotlib (pip install matplotlib).
"""

import argparse
import json
import math
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Colours follow the implementation's role, in a fixed order that passes
# colour-blind separation checks.  Three of them are below 3:1 contrast on
# white, so every line also gets a direct label and its own marker shape.
SURFACE = "#ffffff"
TEXT_1 = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
AXIS = "#bdbdbd"
ROLE_STYLE = {
    "current": ("#257de0", "o"),
    "baseline": ("#f47230", "s"),
    "other": ("#00b894", "D"),
    "difflib": ("#f2a600", "^"),
}
ROLE_ORDER = ["current", "baseline", "other", "difflib"]
LEGEND_LABEL = {"difflib": "difflib (pure Python)"}

STREAM_TITLES = {
    ("uniform", False): ("Uniform lines", "Uniform"),
    ("realistic", False): ("Realistic (code-like) lines", "Realistic"),
    ("realistic", True): ("Realistic lines, autojunk on", "Realistic, autojunk"),
}


def fmt_ms(ms):
    if ms >= 1000:
        return "%.2f s" % (ms / 1000)
    if ms >= 10:
        return "%.0f ms" % ms
    if ms >= 1:
        return "%.1f ms" % ms
    return "%.2f ms" % ms


def ordered_impls(data):
    impls = data["implementations"]
    return sorted(impls, key=lambda i: ROLE_ORDER.index(i["role"]))


def markdown_table(data):
    impls = data["implementations"]  # table columns: slowest-first, as run
    current = next(i for i in impls if i["role"] == "current")["label"]
    head = ["Streams", "Lines"] + [
        "**%s**" % i["label"] if i["role"] == "current" else i["label"] for i in impls
    ]
    head.append("%s vs difflib" % current.split()[-1])
    out = [
        "| " + " | ".join(head) + " |",
        "|---|--:|" + "--:|" * (len(impls) + 1),
    ]
    for row in data["rows"]:
        res = row["results"]
        cells = [
            STREAM_TITLES[(row["mode"], row["autojunk"])][1],
            format(row["lines"], ","),
        ]
        for i in impls:
            t = fmt_ms(res[i["label"]]["best"])
            cells.append("**%s**" % t if i["role"] == "current" else t)
        cells.append("%.0fx" % (res["difflib"]["best"] / res[current]["best"]))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def spread(ys, min_gap):
    """Nudge label positions (log10 space) apart by at least min_gap, keeping order."""
    order = sorted(range(len(ys)), key=lambda i: ys[i])
    pos = [ys[i] for i in order]
    for _ in range(50):
        moved = False
        for k in range(1, len(pos)):
            if pos[k] - pos[k - 1] < min_gap:
                mid = (pos[k] + pos[k - 1]) / 2
                pos[k - 1], pos[k] = mid - min_gap / 2, mid + min_gap / 2
                moved = True
        if not moved:
            break
    out = [0.0] * len(ys)
    for k, i in enumerate(order):
        out[i] = pos[k]
    return out


def plot(data, out_svg, out_png=None):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.ticker import FixedLocator, NullLocator

    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
            "font.size": 10,
            "svg.fonttype": "path",  # text as outlines: renders the same anywhere
            "svg.hashsalt": "cdifflib",  # stable ids, so diffs stay small
            "axes.edgecolor": AXIS,
            "axes.labelcolor": TEXT_2,
            "xtick.color": TEXT_2,
            "ytick.color": TEXT_2,
        }
    )

    impls = ordered_impls(data)
    streams = []
    for row in data["rows"]:
        key = (row["mode"], row["autojunk"])
        if key not in streams:
            streams.append(key)
    sizes = sorted({row["lines"] for row in data["rows"]})
    all_ms = [r["best"] for row in data["rows"] for r in row["results"].values()]
    # Decade ticks spanning the data; a value just under a decade (0.098 ms)
    # shouldn't add a whole empty decade.
    lo_exp = math.floor(math.log10(min(all_ms)) + 0.05)
    hi_exp = math.ceil(math.log10(max(all_ms)) - 0.05)
    lo, hi = 10.0**lo_exp, 10.0**hi_exp
    yticks = [10.0**e for e in range(lo_exp, hi_exp + 1)]
    ylabels = ["%g s" % (t / 1000) if t >= 1000 else "%g ms" % t for t in yticks]

    fig, axes = plt.subplots(
        1, len(streams), figsize=(4 * len(streams), 4.6), sharey=True, facecolor=SURFACE
    )
    if len(streams) == 1:
        axes = [axes]
    fig.subplots_adjust(left=0.07, right=0.905, top=0.75, bottom=0.13, wspace=0.5)

    for ax, key in zip(axes, streams):
        ax.set_facecolor(SURFACE)
        by_size = {
            r["lines"]: r["results"]
            for r in data["rows"]
            if (r["mode"], r["autojunk"]) == key
        }
        ends = []
        for impl in impls:
            colour, marker = ROLE_STYLE[impl["role"]]
            ys = [by_size[n][impl["label"]]["best"] for n in sizes]
            ax.plot(
                sizes,
                ys,
                color=colour,
                linewidth=2,
                marker=marker,
                markersize=7 if marker == "D" else 8,
                markeredgecolor=SURFACE,
                markeredgewidth=1.5,
                zorder=4 if impl["role"] == "current" else 3,
                clip_on=False,
            )
            label = impl["label"]
            if impl["role"] == "other":
                label = label.split()[0]  # drop the version to keep it short
            ends.append((label, ys[-1]))

        # Direct labels at the line ends, in text ink, nudged apart.
        label_y = spread([math.log10(y) for _, y in ends], 0.36)
        for (label, y), ly in zip(ends, label_y):
            ax.annotate(
                label,
                xy=(sizes[-1], y),
                xytext=(sizes[-1] * 1.45, 10**ly),
                va="center",
                ha="left",
                fontsize=9,
                color=TEXT_1,
                annotation_clip=False,
            )

        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlim(sizes[0] * 0.7, sizes[-1] * 1.4)
        ax.set_ylim(lo * 0.6, hi * 1.5)
        ax.xaxis.set_major_locator(FixedLocator(sizes))
        ax.xaxis.set_minor_locator(NullLocator())
        ax.set_xticklabels(
            ["%dk" % (n // 1000) if n >= 1000 else str(n) for n in sizes]
        )
        ax.yaxis.set_major_locator(FixedLocator(yticks))
        ax.yaxis.set_minor_locator(NullLocator())
        ax.set_yticklabels(ylabels)
        ax.grid(axis="y", color=GRID, linewidth=0.8, zorder=0)
        ax.tick_params(length=0, pad=6)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.set_title(
            STREAM_TITLES[key][0], loc="left", fontsize=11, color=TEXT_1, pad=10
        )
        ax.set_xlabel("Lines per stream")

    meta = data["meta"]
    fig.text(
        0.07,
        0.955,
        "Time to diff two similar streams (lower is better)",
        fontsize=14,
        fontweight="bold",
        color=TEXT_1,
    )
    fig.text(
        0.07,
        0.905,
        "Best of ≥%d runs, log scales. %s, Python %s. "
        "All implementations find the same differences."
        % (meta["min_runs"], meta["machine"], meta["python"]),
        fontsize=9.5,
        color=TEXT_2,
    )
    handles = []
    for impl in impls:
        colour, marker = ROLE_STYLE[impl["role"]]
        handles.append(
            Line2D(
                [],
                [],
                color=colour,
                marker=marker,
                linewidth=2,
                markersize=7 if marker == "D" else 8,
                markeredgewidth=0,
                label=LEGEND_LABEL.get(impl["role"], impl["label"]),
            )
        )
    fig.legend(
        handles=handles,
        loc="upper left",
        bbox_to_anchor=(0.063, 0.885),
        ncol=len(handles),
        frameon=False,
        fontsize=9.5,
        labelcolor=TEXT_1,
        handlelength=2.2,
        columnspacing=1.8,
    )

    fig.savefig(out_svg, facecolor=SURFACE, metadata={"Date": None})
    if out_png:
        fig.savefig(out_png, dpi=200, facecolor=SURFACE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data",
        default=os.path.join(ROOT, "docs", "benchmark.json"),
        help="results from tools/benchmark_sweep.py (default docs/benchmark.json)",
    )
    parser.add_argument(
        "--svg",
        default=os.path.join(ROOT, "docs", "benchmark.svg"),
        help="chart to write (default docs/benchmark.svg)",
    )
    parser.add_argument("--png", help="also write a PNG preview here")
    parser.add_argument(
        "--table-only", action="store_true", help="print the table, skip the chart"
    )
    opts = parser.parse_args()

    with open(opts.data) as f:
        data = json.load(f)
    print(markdown_table(data))
    if not opts.table_only:
        plot(data, opts.svg, opts.png)
        print("wrote", opts.svg, opts.png or "")


if __name__ == "__main__":
    main()
