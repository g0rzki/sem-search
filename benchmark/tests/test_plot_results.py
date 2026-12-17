import json

import pandas as pd

import plot_results


def test_recall_summary_has_one_row_per_setting_with_mean_recall():
    recall = pd.DataFrame({
        "mode": ["exact", "exact", "hnsw", "hnsw"],
        "m": [None, None, 16, 16],
        "ef_search": [None, None, 40, 40],
        "recall_at_10": [1.0, 1.0, 0.8, 1.0],
        "database_ms": [10.0, 30.0, 1.0, 3.0],
        "total_ms": [12.0, 32.0, 3.0, 5.0],
        "client_ms": [15.0, 35.0, 6.0, 8.0],
    })

    summary = plot_results.summarise_recall(recall)

    hnsw = summary[summary["mode"] == "hnsw"].iloc[0]
    assert len(summary) == 2
    assert hnsw["m"] == 16 and hnsw["queries"] == 2
    assert hnsw["recall_at_10"] == 0.9
    assert hnsw["database_ms_median"] == 2.0
    assert hnsw["database_ms_p95"] == 2.9


def test_scale_summary_is_ordered_by_size_and_mode():
    scale = pd.DataFrame({
        "documents": [5000, 5000, 1000, 1000],
        "mode": ["keyword", "hnsw", "keyword", "hnsw"],
        "database_ms": [4.0, 2.0, 3.0, 1.0],
        "total_ms": [4.0, 2.0, 3.0, 1.0],
        "client_ms": [4.0, 2.0, 3.0, 1.0],
    })

    summary = plot_results.summarise_scale(scale)

    assert list(zip(summary["documents"], summary["mode"])) == [
        (1000, "hnsw"), (1000, "keyword"), (5000, "hnsw"), (5000, "keyword")]


def test_precision_summary_separates_queries_with_different_words():
    queries = [{"id": "q1", "different_words": False}, {"id": "q2", "different_words": True}]
    precision = pd.DataFrame({
        "query_id": ["q1", "q2"] * 3,
        "mode": ["hnsw", "hnsw", "exact", "exact", "keyword", "keyword"],
        "precision_at_10": [0.6, 0.4, 0.6, 0.4, 0.8, 0.0],
        "unjudged": [0, 0, 0, 0, 0, 1],
    })

    table = plot_results.summarise_precision(precision, queries)

    keyword = table[table["mode"] == "keyword"].set_index("group")
    assert keyword.loc["all queries", "precision_at_10"] == 0.4
    assert keyword.loc["same words", "precision_at_10"] == 0.8
    assert keyword.loc["different words", "precision_at_10"] == 0.0
    assert keyword.loc["all queries", "unjudged"] == 1
    assert len(table) == 9


def test_main_writes_summaries_and_charts(tmp_path):
    rows = []
    for size in (1000, 5000):
        for mode in plot_results.MODES:
            rows.append({"query_id": "q1", "documents": size, "mode": mode,
                         "database_ms": size / 1000, "total_ms": 2.0, "client_ms": 3.0})
    pd.DataFrame(rows).to_csv(tmp_path / "scale.csv", index=False)
    pd.DataFrame({"entries": [5000, 1000], "build_ms": [900.0, 150.0],
                  "hnsw_bytes": [8e6, 2e6], "gin_bytes": [1e6, 2e5]}).to_csv(
        tmp_path / "scale_builds.csv", index=False)
    pd.DataFrame({"target": ["gateway", "direct"], "overhead_ms": [3.0, 1.0],
                  "client_ms": [5.0, 3.0], "total_ms": [2.0, 2.0]}).to_csv(
        tmp_path / "overhead.csv", index=False)
    query_file = tmp_path / "queries.json"
    query_file.write_text(json.dumps([{"id": "q1", "different_words": True}]))

    plot_results.main(["--results", str(tmp_path), "--queries", str(query_file)])

    written = sorted(path.name for path in tmp_path.iterdir())
    assert "scale.png" in written and "scale_builds.png" in written
    assert "scale_summary.csv" in written and "overhead_summary.csv" in written
    # No recall or precision results, so nothing is written for them.
    assert "recall.png" not in written and "precision.png" not in written


def test_main_writes_recall_chart(tmp_path):
    rows = [{"query_id": "q1", "mode": "exact", "m": None, "ef_search": None,
             "recall_at_10": 1.0, "database_ms": 40.0, "total_ms": 44.0, "client_ms": 45.0}]
    for m in (8, 16):
        for ef_search in (10, 40):
            rows.append({"query_id": "q1", "mode": "hnsw", "m": m, "ef_search": ef_search,
                         "recall_at_10": 0.9, "database_ms": 2.0, "total_ms": 5.0,
                         "client_ms": 6.0})
    pd.DataFrame(rows).to_csv(tmp_path / "recall.csv", index=False)

    plot_results.main(["--results", str(tmp_path)])

    assert (tmp_path / "recall.png").stat().st_size > 0
    assert len(pd.read_csv(tmp_path / "recall_summary.csv")) == 5
