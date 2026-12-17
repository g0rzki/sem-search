"""Turns the CSV files of run_benchmark.py into summary tables and charts.

Each experiment is processed only if its file exists in the results folder. The tables
(*_summary.csv) give the median and the 95th percentile over the queries; the charts are PNG
files in the same folder.
"""
import argparse
import json
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")  # writes files, never opens a window
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FixedLocator, FuncFormatter  # noqa: E402

HERE = Path(__file__).resolve().parent
MODES = ["hnsw", "exact", "keyword"]
# Every chart gives a search mode the same colour.
MODE_COLORS = {"hnsw": "#257de0", "exact": "#f47230", "keyword": "#00b894"}
# HNSW m values are ordered, so they are shades of the hnsw blue, light to dark.
M_COLORS = {8: "#84b9f3", 16: "#257de0", 32: "#0f4a96"}
TEXT, MUTED, GRID = "#191919", "#666666", "#e3e3e3"
GROUPS = ["all queries", "same words", "different words"]


def quantiles(frame: pd.DataFrame, by: list, columns: list) -> pd.DataFrame:
    """Number of queries and the median and 95th percentile of each column per group."""
    grouped = frame.groupby(by, dropna=False, sort=False)
    table = pd.DataFrame({"queries": grouped.size()})
    for column in columns:
        table[f"{column}_median"] = grouped[column].median().round(3)
        table[f"{column}_p95"] = grouped[column].quantile(0.95).round(3)
    return table


def summarise_recall(recall: pd.DataFrame) -> pd.DataFrame:
    recall = recall.astype({"m": "Int64", "ef_search": "Int64"})
    by = ["mode", "m", "ef_search"]
    table = quantiles(recall, by, ["database_ms", "total_ms", "client_ms"])
    table.insert(1, "recall_at_10", recall.groupby(by, dropna=False, sort=False)
                 ["recall_at_10"].mean().round(4))
    return table.reset_index()


def summarise_scale(scale: pd.DataFrame) -> pd.DataFrame:
    table = quantiles(scale, ["documents", "mode"], ["database_ms", "total_ms", "client_ms"])
    return table.reset_index().sort_values(["documents", "mode"], key=_mode_order)


def summarise_overhead(overhead: pd.DataFrame) -> pd.DataFrame:
    return quantiles(overhead, ["target"], ["overhead_ms", "client_ms", "total_ms"]).reset_index()


def summarise_precision(precision: pd.DataFrame, queries: list) -> pd.DataFrame:
    """Mean precision@10 per mode for all manual queries and separately for the queries
    that use the words of the documents and those that use different words."""
    different = {query["id"]: query["different_words"] for query in queries}
    precision = precision.assign(
        group=precision["query_id"].map(different).map(
            {False: "same words", True: "different words"}))
    rows = []
    for mode in MODES:
        for group in GROUPS:
            selected = precision[(precision["mode"] == mode)
                                 & ((group == "all queries") | (precision["group"] == group))]
            rows.append({"mode": mode, "group": group, "queries": len(selected),
                         "precision_at_10": round(selected["precision_at_10"].mean(), 3),
                         "unjudged": int(selected["unjudged"].sum())})
    return pd.DataFrame(rows)


def _mode_order(column: pd.Series) -> pd.Series:
    return column.map(MODES.index) if column.name == "mode" else column


def figure(columns: int = 1, width: float = 7.0):
    fig, axes = plt.subplots(1, columns, figsize=(width, 4.2), squeeze=False)
    for ax in axes[0]:
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(GRID)
        ax.tick_params(which="both", colors=MUTED, labelsize=8.5, length=0)
        ax.grid(color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
        ax.xaxis.label.set_color(MUTED)
        ax.yaxis.label.set_color(MUTED)
    return fig, axes[0]


def finish(fig, title: str, path: Path) -> None:
    fig.suptitle(title, x=0.01, ha="left", color=TEXT, fontsize=11)
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor="white")
    plt.close(fig)


def line(ax, x, y, color, label):
    ax.plot(x, y, color=color, linewidth=1.6, marker="o", markersize=6,
            markeredgecolor="white", markeredgewidth=1.2, label=label, solid_capstyle="round")


def thousands(value, _position) -> str:
    return f"{round(value / 1000, 1):g}k" if value >= 1000 else f"{value:g}"


def log_axis(axis) -> None:
    """Plain numbers on a log axis; between powers of ten only 2 and 5 are labelled."""
    axis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}"))
    axis.set_minor_formatter(FuncFormatter(
        lambda value, _: f"{value:g}" if f"{value:.0e}"[0] in "25" else ""))


def plot_recall(summary: pd.DataFrame, path: Path) -> None:
    """Recall (left) and database time (right) of HNSW against ef_search, one line per m."""
    fig, (recall_ax, time_ax) = figure(columns=2, width=8.6)
    hnsw = summary[summary["mode"] == "hnsw"]
    for m, rows in hnsw.groupby("m"):
        rows = rows.sort_values("ef_search")
        for ax, column in ((recall_ax, "recall_at_10"), (time_ax, "database_ms_median")):
            line(ax, rows["ef_search"], rows[column], M_COLORS.get(int(m), MUTED),
                 f"m = {int(m)}")
    for ax in (recall_ax, time_ax):
        ax.set_xscale("log", base=2)
        ax.xaxis.set_major_locator(FixedLocator(sorted(hnsw["ef_search"].unique())))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}"))
        ax.xaxis.set_minor_locator(FixedLocator([]))
        ax.set_xlabel("ef_search")
    recall_ax.axhline(1.0, color=MODE_COLORS["exact"], linewidth=1.2, linestyle="--")
    recall_ax.annotate("exact scan = 1 (ground truth)", (0, 1.0), xytext=(4, 3),
                       xycoords=("axes fraction", "data"), textcoords="offset points",
                       color=TEXT, fontsize=8.5)
    recall_ax.set_ylim(top=1.02)
    recall_ax.set_ylabel("mean recall@10")
    recall_ax.legend(frameon=False, fontsize=8.5, labelcolor=TEXT, loc="lower right")
    # The exact scan is an order of magnitude slower, so it is written, not plotted.
    time_ax.set_ylim(0, hnsw["database_ms_median"].max() * 1.15)
    time_ax.set_ylabel("median database time, ms")
    exact = summary[summary["mode"] == "exact"]
    if not exact.empty:
        time_ax.annotate(f"exact scan: {exact['database_ms_median'].iloc[0]:.1f} ms "
                         "(outside the axis)", (0.02, 0.98), xycoords="axes fraction",
                         va="top", color=TEXT, fontsize=8.5)
    finish(fig, "HNSW: recall and query time against ef_search", path)


def plot_scale(summary: pd.DataFrame, path: Path) -> None:
    fig, (ax,) = figure()
    for mode in MODES:
        rows = summary[summary["mode"] == mode].sort_values("documents")
        line(ax, rows["documents"], rows["database_ms_median"], MODE_COLORS[mode], mode)
        last = rows.iloc[-1]
        ax.annotate(mode, (last["documents"], last["database_ms_median"]), xytext=(6, 0),
                    textcoords="offset points", va="center", color=TEXT, fontsize=8.5)
    ax.set_yscale("log")
    log_axis(ax.yaxis)
    ax.xaxis.set_major_formatter(FuncFormatter(thousands))
    ax.set_xticks(sorted(summary["documents"].unique()))
    ax.set_xlabel("documents in the index")
    ax.set_ylabel("median database time per query, ms (log scale)")
    ax.legend(frameon=False, fontsize=8.5, labelcolor=TEXT, loc="upper left")
    finish(fig, "Query time and collection size", path)


def plot_builds(builds: pd.DataFrame, path: Path) -> None:
    builds = builds.sort_values("entries")
    fig, (left, right) = figure(columns=2, width=8.0)
    line(left, builds["entries"], builds["build_ms"] / 1000, MODE_COLORS["hnsw"], "HNSW")
    left.set_ylabel("build time, s")
    line(right, builds["entries"], builds["hnsw_bytes"] / 1e6, MODE_COLORS["hnsw"], "HNSW")
    line(right, builds["entries"], builds["gin_bytes"] / 1e6, MODE_COLORS["keyword"],
         "GIN (full text)")
    right.set_ylabel("index size, MB")
    right.legend(frameon=False, fontsize=8.5, labelcolor=TEXT, loc="upper left")
    for ax in (left, right):
        ax.set_xticks(builds["entries"])
        ax.xaxis.set_major_formatter(FuncFormatter(thousands))
        ax.set_xlabel("documents in the index")
        ax.set_ylim(bottom=0)
    finish(fig, "Building the HNSW index (m = 16, ef_construction = 64)", path)


def plot_precision(table: pd.DataFrame, path: Path) -> None:
    fig, (ax,) = figure()
    width = 0.24
    for offset, mode in enumerate(MODES):
        rows = table[table["mode"] == mode].set_index("group").loc[GROUPS]
        positions = [group + (offset - 1) * (width + 0.02) for group in range(len(GROUPS))]
        bars = ax.bar(positions, rows["precision_at_10"], width=width,
                      color=MODE_COLORS[mode], label=mode)
        ax.bar_label(bars, fmt="%.2f", padding=2, color=TEXT, fontsize=8)
    labels = [f"{group}\n({count} queries)" for group, count in
              zip(GROUPS, table[table["mode"] == "hnsw"].set_index("group").loc[GROUPS]
                  ["queries"])]
    ax.set_xticks(range(len(GROUPS)), labels)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("mean precision@10")
    ax.grid(axis="x", visible=False)
    ax.legend(frameon=False, fontsize=8.5, labelcolor=TEXT, ncols=3, loc="upper right")
    finish(fig, "Relevance of the top 10 results (judged pool)", path)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument("--queries", type=Path, default=HERE / "queries.json")
    args = parser.parse_args(argv)
    results = args.results

    def read(name):
        path = results / f"{name}.csv"
        return pd.read_csv(path) if path.exists() else None

    def save(table, name):
        table.to_csv(results / f"{name}_summary.csv", index=False)
        print(f"{name}_summary.csv")

    if (recall := read("recall")) is not None:
        summary = summarise_recall(recall)
        save(summary, "recall")
        plot_recall(summary, results / "recall.png")
    if (scale := read("scale")) is not None:
        summary = summarise_scale(scale)
        save(summary, "scale")
        plot_scale(summary, results / "scale.png")
    if (builds := read("scale_builds")) is not None:
        plot_builds(builds, results / "scale_builds.png")
    if (overhead := read("overhead")) is not None:
        save(summarise_overhead(overhead), "overhead")
    if (precision := read("precision")) is not None:
        queries = json.loads(args.queries.read_text(encoding="utf-8"))
        table = summarise_precision(precision, queries)
        save(table, "precision")
        plot_precision(table, results / "precision.png")


if __name__ == "__main__":
    main()
