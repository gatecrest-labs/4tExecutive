"""Tests for the widget catalog and data lookup."""

from datetime import UTC, datetime, timedelta

import pytest

import app.sources as sources_module
from app import metrics_db
from app.metrics_db import init_db, insert_metric_points, write_snapshot
from app.widgets import (
    BASELINES,
    SPARKLINE_WINDOWS,
    WIDGET_CATALOG,
    _current_summary,
    _downsample,
    _freshness_collected_at,
    _is_stale,
    annotate,
    default_layout,
    gauge_geometry,
    get_widget_series,
    get_widget_value,
    group_by_system,
)


def _iso(minutes_ago: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat()


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(metrics_db, "DB_PATH", tmp_path / "metrics.db")
    monkeypatch.setattr(sources_module, "SOURCES_PATH", tmp_path / "sources.json")
    init_db()


def test_catalog_contains_expected_widget_types():
    assert "4thealth.hygiene_score" in WIDGET_CATALOG
    assert "4thealth.version_compliance" in WIDGET_CATALOG
    assert "4tlog.log_volume_trend" in WIDGET_CATALOG
    entry = WIDGET_CATALOG["4thealth.hygiene_score"]
    assert entry["source_system"] == "4thealth"
    assert entry["metric_type"] == "summary"


def test_get_widget_value_returns_field_from_latest_snapshot():
    write_snapshot("4thealth-east", "summary", {"hygiene_score": 92}, "2026-08-24T10:00:00Z")
    widget = {"type": "4thealth.hygiene_score", "source_instance": "4thealth-east"}

    result = get_widget_value(widget)

    assert result == {"value": 92, "collected_at": "2026-08-24T10:00:00Z", "rag": "green"}


def test_get_widget_value_rag_amber_between_thresholds():
    write_snapshot("s1", "summary", {"hygiene_score": 80}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    assert get_widget_value(widget)["rag"] == "amber"


def test_get_widget_value_rag_red_below_thresholds():
    write_snapshot("s1", "summary", {"hygiene_score": 40}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    assert get_widget_value(widget)["rag"] == "red"


def test_get_widget_value_no_rag_key_for_informational_widget():
    write_snapshot("s1", "summary", {"rule_count_total": 14200}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.rule_count_total", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert "rag" not in result


def test_get_widget_value_rag_none_when_value_missing_but_sweep_completed():
    write_snapshot(
        "s1",
        "summary",
        {"some_other_field": 1, "hygiene_sweep_status": "ok"},
        "2026-08-27T10:00:00Z",
    )
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["value"] is None
    assert result["rag"] is None


def test_get_widget_value_hygiene_score_missing_entirely_is_pending():
    write_snapshot("s1", "summary", {"some_other_field": 1}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["value"] is None
    assert result["pending"] is True


def test_get_widget_value_rag_lower_direction_for_pending_config_diffs():
    write_snapshot("s1", "summary", {"pending_config_diff_count": 0}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.pending_config_diffs", "source_instance": "s1"}
    assert get_widget_value(widget)["rag"] == "green"

    write_snapshot("s1", "summary", {"pending_config_diff_count": 3}, "2026-08-27T10:01:00Z")
    assert get_widget_value(widget)["rag"] == "amber"

    write_snapshot("s1", "summary", {"pending_config_diff_count": 9}, "2026-08-27T10:02:00Z")
    assert get_widget_value(widget)["rag"] == "red"


def test_get_widget_value_rag_string_ok_for_backup_status():
    write_snapshot("s1", "summary", {"last_backup_status": "ok"}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.last_backup_status", "source_instance": "s1"}
    assert get_widget_value(widget)["rag"] == "green"

    write_snapshot("s1", "summary", {"last_backup_status": "failed: disk full"}, "2026-08-27T10:01:00Z")
    assert get_widget_value(widget)["rag"] == "red"


def test_widget_catalog_backup_widget_relabeled():
    # Disambiguated from FortiGate device configuration backup age (a
    # future "device_backup" metric) — this widget is 4thealth-plus's own
    # application config backup.
    assert WIDGET_CATALOG["4thealth.last_backup_status"]["label"] == "4thealth-plus App Config Backup"


def test_get_widget_value_returns_none_when_no_snapshot_yet():
    widget = {"type": "4thealth.hygiene_score", "source_instance": "unpolled-source"}
    assert get_widget_value(widget) is None


def test_get_widget_value_raises_for_unknown_widget_type():
    widget = {"type": "not.a.real.widget", "source_instance": "x"}
    with pytest.raises(KeyError):
        get_widget_value(widget)


def test_get_widget_value_hygiene_score_zero_before_sweep_completes_is_pending():
    write_snapshot(
        "s1",
        "summary",
        {"hygiene_score": 0, "hygiene_sweep_status": "running"},
        "2026-08-27T10:00:00Z",
    )
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["pending"] is True
    assert "rag" not in result


def test_get_widget_value_hygiene_score_missing_sweep_status_is_pending():
    write_snapshot("s1", "summary", {"hygiene_score": 0}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["pending"] is True


def test_get_widget_value_hygiene_score_zero_after_sweep_completes_is_real_red():
    write_snapshot(
        "s1",
        "summary",
        {"hygiene_score": 0, "hygiene_sweep_status": "ok"},
        "2026-08-27T10:00:00Z",
    )
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert "pending" not in result
    assert result["rag"] == "red"


def test_get_widget_value_hygiene_score_nonzero_before_sweep_completes_is_not_pending():
    write_snapshot(
        "s1",
        "summary",
        {"hygiene_score": 92, "hygiene_sweep_status": "running"},
        "2026-08-27T10:00:00Z",
    )
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert "pending" not in result
    assert result["rag"] == "green"


def test_get_widget_value_version_compliance_zero_before_device_sweep_completes_is_pending():
    write_snapshot(
        "s1",
        "summary",
        {"version_compliance_pct": 0, "device_sweep_status": "running"},
        "2026-08-27T10:00:00Z",
    )
    widget = {"type": "4thealth.version_compliance", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["pending"] is True


def test_gauge_geometry_bands_ordered_red_amber_green():
    geo = gauge_geometry(value=92, green=90, amber=75)

    colors = [band["color"] for band in geo["bands"]]
    assert colors == ["var(--status-failed)", "var(--status-amber)", "var(--status-ok)"]


def test_gauge_geometry_needle_at_zero_points_left():
    geo = gauge_geometry(value=0, green=90, amber=75)

    assert geo["needle_x"] == pytest.approx(geo["cx"] - 65, abs=0.01)
    assert geo["needle_y"] == pytest.approx(geo["cy"], abs=0.01)


def test_gauge_geometry_needle_at_max_points_right():
    geo = gauge_geometry(value=100, green=90, amber=75)

    assert geo["needle_x"] == pytest.approx(geo["cx"] + 65, abs=0.01)
    assert geo["needle_y"] == pytest.approx(geo["cy"], abs=0.01)


def test_gauge_geometry_clamps_out_of_range_value():
    geo = gauge_geometry(value=150, green=90, amber=75)

    assert geo["needle_x"] == pytest.approx(geo["cx"] + 65, abs=0.01)


def test_default_layout_empty_when_no_sources():
    layout = default_layout()
    assert layout == []


def test_default_layout_no_longer_includes_host_metrics():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")

    layout = default_layout()

    types = {w["type"] for w in layout}
    assert "4texecutive.cpu_percent" not in types
    assert "4texecutive.memory_percent" not in types
    assert "4texecutive.disk_percent" not in types


def test_default_layout_one_widget_per_catalog_entry_per_matching_source():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")

    layout = default_layout()

    fourthealth_widgets = [w for w in layout if w["type"].startswith("4thealth.")]
    types = {w["type"] for w in fourthealth_widgets}
    # ai_usage_24h, device_review_posture, rule_hygiene, and license_status are
    # only added to the auto-generated default when the source's latest
    # snapshot actually carries the corresponding payload field — no snapshot
    # here, so none of them appear.
    excluded = {
        "4thealth.ai_usage_24h",
        "4thealth.device_review_posture",
        "4thealth.rule_hygiene",
        "4thealth.license_status",
        "4thealth.license_expiring_soon",
        "4thealth.firewall_online_count",
    }
    expected = {
        t for t, e in WIDGET_CATALOG.items()
        if e["source_system"] == "4thealth" and t not in excluded
    }
    assert types == expected
    assert all(w["source_instance"] == "4th-1" for w in fourthealth_widgets)


def test_default_layout_skips_disabled_sources():
    sources_module.add_source(
        id="4th-1", system="4thealth", name="A", base_url="https://a", token="t", enabled=False
    )

    layout = default_layout()
    types = {w["type"] for w in layout}
    assert types == set()


def test_default_layout_covers_multiple_source_instances():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")
    sources_module.add_source(id="4th-2", system="4thealth", name="B", base_url="https://b", token="t")

    layout = default_layout()

    instances = {w["source_instance"] for w in layout if w["type"].startswith("4thealth.")}
    assert instances == {"4th-1", "4th-2"}


def test_default_layout_ignores_source_whose_system_has_no_widgets():
    sources_module.add_source(id="x", system="unmapped-system", name="A", base_url="https://a", token="t")

    layout = default_layout()
    types = {w["type"] for w in layout}
    assert types == set()


def test_catalog_contains_firewall_rule_adom_widgets():
    assert "4thealth.firewall_managed_count" in WIDGET_CATALOG
    assert "4thealth.rule_count_total" in WIDGET_CATALOG
    assert "4thealth.adom_count" in WIDGET_CATALOG
    assert WIDGET_CATALOG["4thealth.firewall_managed_count"]["source_system"] == "4thealth"


def test_get_widget_value_for_firewall_managed_count():
    write_snapshot("4thealth-east", "summary", {"firewall_managed_count": 128}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.firewall_managed_count", "source_instance": "4thealth-east"}

    result = get_widget_value(widget)

    assert result == {"value": 128, "collected_at": "2026-08-27T10:00:00Z"}


def test_get_widget_value_for_rule_count_total():
    write_snapshot("4thealth-east", "summary", {"rule_count_total": 14200}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.rule_count_total", "source_instance": "4thealth-east"}

    assert get_widget_value(widget) == {"value": 14200, "collected_at": "2026-08-27T10:00:00Z"}


def test_get_widget_value_for_adom_count():
    write_snapshot("4thealth-east", "summary", {"adom_count": 9}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.adom_count", "source_instance": "4thealth-east"}

    assert get_widget_value(widget) == {"value": 9, "collected_at": "2026-08-27T10:00:00Z"}


def test_get_widget_value_for_version_breakdown_returns_dict_value():
    write_snapshot(
        "4thealth-east",
        "summary",
        {"version_breakdown": {"7.4.5": 62, "7.2.9": 41, "7.0.14": 25}},
        "2026-08-27T10:00:00Z",
    )
    widget = {"type": "4thealth.version_breakdown", "source_instance": "4thealth-east"}

    result = get_widget_value(widget)

    assert result == {
        "value": {"7.4.5": 62, "7.2.9": 41, "7.0.14": 25},
        "collected_at": "2026-08-27T10:00:00Z",
    }


def test_catalog_contains_ai_usage_widget():
    assert "4thealth.ai_usage_24h" in WIDGET_CATALOG
    assert WIDGET_CATALOG["4thealth.ai_usage_24h"]["field"] == "ai_usage_24h"


def test_default_layout_excludes_ai_widget_when_ai_not_enabled():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")
    write_snapshot("4th-1", "summary", {"hygiene_score": 92}, "2026-08-27T10:00:00Z")

    layout = default_layout()

    assert "4thealth.ai_usage_24h" not in {w["type"] for w in layout}


def test_default_layout_excludes_ai_widget_when_source_never_polled():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")

    layout = default_layout()

    assert "4thealth.ai_usage_24h" not in {w["type"] for w in layout}


def test_default_layout_includes_ai_widget_when_ai_enabled_true():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")
    write_snapshot(
        "4th-1", "summary",
        {"ai_enabled": True, "ai_connection_count_24h": 340, "ai_estimated_cost_24h_usd": 4.10},
        "2026-08-27T10:00:00Z",
    )

    layout = default_layout()

    ai_widgets = [w for w in layout if w["type"] == "4thealth.ai_usage_24h"]
    assert len(ai_widgets) == 1
    assert ai_widgets[0]["source_instance"] == "4th-1"


def test_default_layout_excludes_tier2_widgets_when_source_has_no_rollups():
    """A 4thealth+ release without Tier 2 must not get two always-empty tiles."""
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")
    write_snapshot("4th-1", "summary", {"hygiene_score": 92}, "2026-08-27T10:00:00Z")

    types = {w["type"] for w in default_layout()}

    assert "4thealth.device_review_posture" not in types
    assert "4thealth.rule_hygiene" not in types


def test_default_layout_includes_device_review_posture_when_rollup_present():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")
    write_snapshot(
        "4th-1", "summary",
        {"device_review": {"devices_reviewed": 10, "devices_with_failures": 1}},
        "2026-08-27T10:00:00Z",
    )

    widgets = [w for w in default_layout() if w["type"] == "4thealth.device_review_posture"]

    assert len(widgets) == 1
    assert widgets[0]["source_instance"] == "4th-1"


def test_default_layout_includes_rule_hygiene_when_rollup_present():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")
    write_snapshot(
        "4th-1", "summary",
        {"rule_hygiene": {"rule_findings_total": 100, "rule_findings_by_type": {"shadow": 4}}},
        "2026-08-27T10:00:00Z",
    )

    widgets = [w for w in default_layout() if w["type"] == "4thealth.rule_hygiene"]

    assert len(widgets) == 1
    assert widgets[0]["source_instance"] == "4th-1"


def test_catalog_contains_host_metric_widgets():
    assert "4texecutive.cpu_percent" in WIDGET_CATALOG
    assert "4texecutive.memory_percent" in WIDGET_CATALOG
    assert "4texecutive.disk_percent" in WIDGET_CATALOG
    assert WIDGET_CATALOG["4texecutive.cpu_percent"]["source_system"] == "4texecutive"


def test_get_widget_value_for_host_cpu_percent():
    write_snapshot("_self", "summary", {"cpu_percent": 34.5, "memory_percent": 61.2, "disk_percent": 47.0}, "2026-08-27T10:00:00Z")
    widget = {"type": "4texecutive.cpu_percent", "source_instance": "_self"}

    assert get_widget_value(widget) == {"value": 34.5, "collected_at": "2026-08-27T10:00:00Z"}


def test_downsample_returns_points_unchanged_when_under_limit():
    points = [("t0", 1), ("t1", 2), ("t2", 3)]
    assert _downsample(points, max_points=80) == points


def test_downsample_returns_points_unchanged_when_exactly_at_limit():
    points = [(f"t{i}", i) for i in range(80)]
    assert _downsample(points, max_points=80) == points


def test_downsample_buckets_to_max_points_when_over_limit():
    points = [(f"t{i}", i) for i in range(100)]
    result = _downsample(points, max_points=10)
    assert len(result) == 10


def test_downsample_first_bucket_averages_and_rounds_int_inputs():
    points = [(f"t{i}", i) for i in range(100)]
    result = _downsample(points, max_points=10)
    assert result[0][0] == "t0"
    assert result[0][1] == round(sum(range(10)) / 10)


def test_downsample_keeps_float_precision_for_float_inputs():
    points = [(f"t{i}", i + 0.5) for i in range(20)]
    result = _downsample(points, max_points=5)
    assert len(result) == 5
    first_chunk_avg = sum(i + 0.5 for i in range(4)) / 4
    assert result[0][1] == round(first_chunk_avg, 2)


def test_downsample_empty_list_returns_empty_list():
    assert _downsample([], max_points=80) == []


def test_downsample_non_multiple_case_produces_exact_output_count():
    """Test non-multiple input size (n=100, max_points=80) produces exactly max_points buckets."""
    points = [(f"t{i}", i) for i in range(100)]
    result = _downsample(points, max_points=80)
    assert len(result) == 80


def test_catalog_marks_expected_widgets_with_chart_type():
    line_types = [
        "4thealth.firewall_online_count",
        "4thealth.firewall_managed_count",
        "4thealth.rule_count_total",
        "4thealth.ai_usage_24h",
        "4texecutive.cpu_percent",
        "4texecutive.memory_percent",
        "4texecutive.disk_percent",
    ]
    for widget_type in line_types:
        assert WIDGET_CATALOG[widget_type]["chart_type"] == "line"
    assert WIDGET_CATALOG["4thealth.version_breakdown"]["chart_type"] == "bar"
    assert "chart_type" not in WIDGET_CATALOG["4thealth.hygiene_score"]
    assert "chart_type" not in WIDGET_CATALOG["4thealth.last_backup_status"]
    assert "chart_type" not in WIDGET_CATALOG["4thealth.adom_count"]


def test_get_widget_series_delegates_to_get_widget_value_for_unflagged_widget():
    write_snapshot("s1", "summary", {"hygiene_score": 92}, "2026-08-27T10:00:00Z")
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert result == {"value": 92, "collected_at": "2026-08-27T10:00:00Z", "rag": "green"}
    assert "chart" not in result


def test_get_widget_series_line_builds_points_from_history_within_range():
    write_snapshot("s1", "summary", {"firewall_managed_count": 10}, _iso(600))
    write_snapshot("s1", "summary", {"firewall_managed_count": 20}, _iso(30))
    write_snapshot("s1", "summary", {"firewall_managed_count": 30}, _iso(5))
    widget = {"type": "4thealth.firewall_managed_count", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert result["chart"] == "line"
    assert [v for _, v in result["points"]] == [10, 20, 30]
    assert result["min"] == 10
    assert result["max"] == 30
    assert result["collected_at"] is not None


def test_get_widget_series_line_excludes_snapshots_outside_range():
    write_snapshot("s1", "summary", {"firewall_managed_count": 999}, _iso(60 * 24 * 40))  # 40 days ago
    write_snapshot("s1", "summary", {"firewall_managed_count": 5}, _iso(10))
    widget = {"type": "4thealth.firewall_managed_count", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert [v for _, v in result["points"]] == [5]


def test_get_widget_series_line_no_history_returns_empty_chart():
    widget = {"type": "4thealth.firewall_managed_count", "source_instance": "unpolled"}

    result = get_widget_series(widget, "1d")

    assert result == {
        "chart": "line",
        "points": [],
        "min": None,
        "max": None,
        "extra_label": None,
        "delta": None,
        "range_label": "30d",
        "breakdown": None,
        "by_feature": None,
        "collected_at": None,
    }


def test_get_widget_series_bar_uses_latest_snapshot_only_ignoring_range():
    write_snapshot(
        "s1", "summary",
        {"version_breakdown": {"7.4.5": 62, "7.2.9": 41}},
        _iso(5),
    )
    widget = {"type": "4thealth.version_breakdown", "source_instance": "s1"}

    result = get_widget_series(widget, "4h")

    assert result["chart"] == "bar"
    assert result["data"] == {"7.4.5": 62, "7.2.9": 41}
    assert result["collected_at"] is not None


def test_get_widget_series_bar_no_snapshot_returns_empty_chart():
    widget = {"type": "4thealth.version_breakdown", "source_instance": "unpolled"}

    result = get_widget_series(widget, "1d")

    assert result == {"chart": "bar", "data": {}, "eol_versions": [], "collected_at": None}


def test_get_widget_series_version_breakdown_handles_new_eol_shape():
    write_snapshot(
        "s1", "summary",
        {"version_breakdown": {"7.4.5": {"count": 12, "eol": False}, "6.4.2": {"count": 3, "eol": True}}},
        "2026-08-28T09:00:00Z",
    )
    widget = {"type": "4thealth.version_breakdown", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {"7.4.5": 12, "6.4.2": 3}
    assert result["eol_versions"] == ["6.4.2"]


def test_get_widget_series_version_breakdown_handles_old_flat_shape():
    write_snapshot(
        "s1", "summary", {"version_breakdown": {"7.4.5": 12, "6.4.2": 3}}, "2026-08-28T09:00:00Z",
    )
    widget = {"type": "4thealth.version_breakdown", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {"7.4.5": 12, "6.4.2": 3}
    assert result["eol_versions"] == []


def test_get_widget_series_version_breakdown_omits_entries_without_a_numeric_count():
    """Malformed entries are dropped, so bar_chart never divides by a non-number."""
    write_snapshot(
        "s1", "summary",
        {
            "version_breakdown": {
                "7.4.5": {"count": 12, "eol": False},
                "7.2.9": {"eol": True},
                "7.0.14": "not-a-number",
                "6.4.2": {"count": None, "eol": True},
                "6.2.1": {"count": True},
            }
        },
        "2026-08-28T09:00:00Z",
    )
    widget = {"type": "4thealth.version_breakdown", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {"7.4.5": 12}
    assert result["eol_versions"] == []
    assert all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in result["data"].values()
    )


def test_get_widget_series_version_breakdown_empty_when_no_data():
    widget = {"type": "4thealth.version_breakdown", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {}
    assert result["eol_versions"] == []


def test_catalog_has_device_review_posture_widget():
    entry = WIDGET_CATALOG["4thealth.device_review_posture"]
    assert entry["source_system"] == "4thealth"
    assert entry["chart_type"] == "bar"
    assert entry["default_size"] == "2x2"


def test_get_widget_series_device_review_posture_computes_pass_fail_and_rag():
    write_snapshot(
        "s1", "summary",
        {
            "device_review": {
                "devices_reviewed": 42,
                "devices_with_failures": 7,
                "findings_by_severity": {"critical": 1, "high": 3, "medium": 9, "low": 4},
                "top_failing_checks": [{"check": "default_admin", "count": 5}],
                "collected_at": "2026-08-28T06:00:00Z",
            }
        },
        "2026-08-28T09:00:00Z",
    )
    widget = {"type": "4thealth.device_review_posture", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {"Passing": 35, "Failing": 7}
    assert result["top_failing_checks"] == [{"check": "default_admin", "count": 5}]
    assert result["collected_at"] == "2026-08-28T09:00:00Z"
    assert result["rollup_collected_at"] == "2026-08-28T06:00:00Z"
    assert result["rag"] == "red"


def test_get_widget_series_device_review_posture_collected_at_is_poll_time_not_rollup_time():
    """collected_at must stay the 4tExecutive poll time like every other widget.

    The device-review rollup carries its own (legitimately much older, up to
    48h) timestamp; exposing that as collected_at poisoned the dashboard
    posture strip's freshness aggregate, which compares collected_at against
    2 * poll_interval_minutes.
    """
    write_snapshot(
        "s1", "summary",
        {
            "device_review": {
                "devices_reviewed": 20,
                "devices_with_failures": 2,
                "findings_by_severity": {"critical": 0},
                "top_failing_checks": [],
                "collected_at": "2026-08-26T01:00:00Z",
            }
        },
        "2026-08-28T09:00:00Z",
    )
    widget = {"type": "4thealth.device_review_posture", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["collected_at"] == "2026-08-28T09:00:00Z"
    assert result["rollup_collected_at"] == "2026-08-26T01:00:00Z"


def test_get_widget_series_device_review_posture_green_when_no_critical_findings():
    write_snapshot(
        "s1", "summary",
        {
            "device_review": {
                "devices_reviewed": 10, "devices_with_failures": 0,
                "findings_by_severity": {"critical": 0, "high": 0, "medium": 0, "low": 0},
                "top_failing_checks": [], "collected_at": "2026-08-28T06:00:00Z",
            }
        },
        "2026-08-28T09:00:00Z",
    )
    widget = {"type": "4thealth.device_review_posture", "source_instance": "s1"}

    assert get_widget_series(widget, "30d")["rag"] == "green"


def test_get_widget_series_device_review_posture_no_data_when_rollup_absent():
    write_snapshot("s1", "summary", {"hygiene_score": 90}, "2026-08-28T09:00:00Z")
    widget = {"type": "4thealth.device_review_posture", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {}
    assert "rag" not in result


def test_get_widget_series_device_review_posture_no_data_paths_share_one_shape():
    """Never-polled and polled-without-rollup must return the same key set."""
    never_polled = get_widget_series(
        {"type": "4thealth.device_review_posture", "source_instance": "unpolled"}, "30d"
    )
    write_snapshot("s1", "summary", {"hygiene_score": 90}, "2026-08-28T09:00:00Z")
    rollup_absent = get_widget_series(
        {"type": "4thealth.device_review_posture", "source_instance": "s1"}, "30d"
    )

    expected = {"chart", "data", "top_failing_checks", "collected_at", "rollup_collected_at"}
    assert set(never_polled) == expected
    assert set(rollup_absent) == expected
    # eol_versions is a version_breakdown concern and must not leak in here.
    assert "eol_versions" not in never_polled


def test_get_widget_series_version_breakdown_no_data_shape_has_eol_versions():
    result = get_widget_series(
        {"type": "4thealth.version_breakdown", "source_instance": "unpolled"}, "30d"
    )

    assert set(result) == {"chart", "data", "eol_versions", "collected_at"}
    assert "top_failing_checks" not in result


def test_get_widget_series_ai_usage_charts_connection_count_and_carries_cost():
    write_snapshot(
        "s1", "summary",
        {"ai_usage_24h": {"ai_connection_count_24h": 100, "ai_estimated_cost_24h_usd": 1.5}},
        _iso(30),
    )
    write_snapshot(
        "s1", "summary",
        {"ai_usage_24h": {"ai_connection_count_24h": 340, "ai_estimated_cost_24h_usd": 4.1}},
        _iso(5),
    )
    widget = {"type": "4thealth.ai_usage_24h", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert result["chart"] == "line"
    assert [v for _, v in result["points"]] == [100, 340]
    assert result["extra_label"] == "$4.10 est. cost (24h)"


def test_get_widget_series_downsamples_long_line_series():
    for i in range(200):
        write_snapshot("s1", "summary", {"cpu_percent": i % 100}, _iso(200 - i))
    widget = {"type": "4texecutive.cpu_percent", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert len(result["points"]) <= 80


def test_catalog_has_fleet_availability_widget():
    entry = WIDGET_CATALOG["4thealth.fleet_availability"]
    assert entry["source_system"] == "4thealth"
    assert entry["chart_type"] == "line"
    assert entry["rag"] == {"direction": "ratio", "green": 100, "amber": 90}


def test_default_layout_includes_fleet_availability_and_managed_count_not_online():
    sources_module.add_source(id="4th-1", system="4thealth", name="A", base_url="https://a", token="t")

    layout = default_layout()

    types = {w["type"] for w in layout}
    assert "4thealth.fleet_availability" in types
    assert "4thealth.firewall_managed_count" in types
    assert "4thealth.firewall_online_count" not in types


def test_get_widget_series_fleet_availability_computes_percentage_points():
    write_snapshot(
        "s1", "summary", {"firewall_online_count": 8, "firewall_managed_count": 10}, _iso(30)
    )
    write_snapshot(
        "s1", "summary", {"firewall_online_count": 10, "firewall_managed_count": 10}, _iso(5)
    )
    widget = {"type": "4thealth.fleet_availability", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert result["chart"] == "line"
    assert [v for _, v in result["points"]] == [80.0, 100.0]
    assert result["extra_label"] == "10 / 10 (100%)"
    assert result["rag"] == "green"


def test_get_widget_series_fleet_availability_amber_and_red():
    write_snapshot("s1", "summary", {"firewall_online_count": 9, "firewall_managed_count": 10}, _iso(5))
    result = get_widget_series({"type": "4thealth.fleet_availability", "source_instance": "s1"}, "1d")
    assert result["rag"] == "amber"

    write_snapshot("s1", "summary", {"firewall_online_count": 5, "firewall_managed_count": 10}, _iso(1))
    result = get_widget_series({"type": "4thealth.fleet_availability", "source_instance": "s1"}, "1d")
    assert result["rag"] == "red"


def test_get_widget_series_fleet_availability_skips_snapshots_missing_a_side():
    write_snapshot("s1", "summary", {"firewall_online_count": 8}, _iso(10))
    write_snapshot("s1", "summary", {"firewall_online_count": 9, "firewall_managed_count": 10}, _iso(5))

    result = get_widget_series({"type": "4thealth.fleet_availability", "source_instance": "s1"}, "1d")

    assert len(result["points"]) == 1


def test_get_widget_series_fleet_availability_rag_uses_raw_latest_not_downsampled_average():
    for i in range(97):
        write_snapshot(
            "s1", "summary", {"firewall_online_count": 10, "firewall_managed_count": 10}, _iso(300 - i)
        )
    # A transient dip a few minutes ago, followed by a fully healthy latest reading. Once
    # bucket-averaged together by _downsample, this pair would drag the last bucket's average
    # down to 75% (red), even though the raw latest snapshot is 100% (green).
    write_snapshot("s1", "summary", {"firewall_online_count": 5, "firewall_managed_count": 10}, _iso(3))
    write_snapshot("s1", "summary", {"firewall_online_count": 10, "firewall_managed_count": 10}, _iso(1))

    result = get_widget_series({"type": "4thealth.fleet_availability", "source_instance": "s1"}, "30d")

    assert len(result["points"]) <= 80
    assert result["rag"] == "green"


def test_get_widget_series_fleet_availability_delta_rounded_for_float_values():
    write_snapshot("s1", "summary", {"firewall_online_count": 8, "firewall_managed_count": 10}, _iso(30))
    write_snapshot("s1", "summary", {"firewall_online_count": 5, "firewall_managed_count": 6}, _iso(5))

    result = get_widget_series({"type": "4thealth.fleet_availability", "source_instance": "s1"}, "1d")

    assert result["delta"] == 3.3


def test_get_widget_series_line_includes_delta_when_two_or_more_points():
    write_snapshot("s1", "summary", {"rule_count_total": 100}, _iso(600))
    write_snapshot("s1", "summary", {"rule_count_total": 130}, _iso(5))

    result = get_widget_series({"type": "4thealth.rule_count_total", "source_instance": "s1"}, "30d")

    assert result["delta"] == 30


def test_get_widget_series_line_delta_none_with_one_point():
    write_snapshot("s1", "summary", {"rule_count_total": 100}, _iso(5))

    result = get_widget_series({"type": "4thealth.rule_count_total", "source_instance": "s1"}, "1d")

    assert result["delta"] is None


def test_get_widget_series_line_delta_none_with_no_history():
    result = get_widget_series({"type": "4thealth.rule_count_total", "source_instance": "s1"}, "1d")

    assert result["delta"] is None


def test_catalog_has_rule_hygiene_widget_with_no_rag():
    entry = WIDGET_CATALOG["4thealth.rule_hygiene"]
    assert entry["source_system"] == "4thealth"
    assert entry["chart_type"] == "bar"
    assert "rag" not in entry


def test_get_widget_series_rule_hygiene_bar_charts_findings_by_type():
    write_snapshot(
        "s1", "summary",
        {"rule_hygiene": {"rule_findings_total": 118, "rule_findings_by_type": {"shadow": 5, "unhit": 65}}},
        _iso(5),
    )
    widget = {"type": "4thealth.rule_hygiene", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["chart"] == "bar"
    assert result["data"] == {"Shadow": 5, "Unhit": 65}
    assert "rag" not in result


def test_get_widget_series_rule_hygiene_humanizes_snake_case_finding_names():
    write_snapshot(
        "s1", "summary",
        {
            "rule_hygiene": {
                "rule_findings_total": 130,
                "rule_findings_by_type": {"missing_security_profile": 7, "unused_objects": 123},
            }
        },
        _iso(5),
    )
    widget = {"type": "4thealth.rule_hygiene", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    # missing_security_profile gets an explicit short override (see
    # widgets.py) rather than the generic title-case humanization, since even
    # rotated it's long enough to crowd its neighbor in the bar chart.
    assert result["data"] == {"Missing Profile": 7, "Unused Objects": 123}


def test_get_widget_series_rule_hygiene_empty_when_no_findings_by_type():
    write_snapshot(
        "s1", "summary",
        {"rule_hygiene": {"rule_findings_total": 118, "rule_findings_by_type": {}}},
        _iso(5),
    )
    widget = {"type": "4thealth.rule_hygiene", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result == {"chart": "bar", "data": {}, "collected_at": None}


def test_get_widget_series_ai_usage_includes_by_feature_breakdown_when_present():
    write_snapshot(
        "s1", "summary",
        {
            "ai_usage_24h": {"ai_connection_count_24h": 12, "ai_estimated_cost_24h_usd": 0.41},
            "ai_usage_by_feature": {"device_review_summary": {"calls": 5, "cost_usd": 0.2, "failures": 0}},
        },
        _iso(5),
    )
    widget = {"type": "4thealth.ai_usage_24h", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert result["by_feature"] == {"device_review_summary": {"calls": 5, "cost_usd": 0.2, "failures": 0}}


def test_get_widget_series_ai_usage_by_feature_absent_when_not_in_payload():
    write_snapshot(
        "s1", "summary",
        {"ai_usage_24h": {"ai_connection_count_24h": 12, "ai_estimated_cost_24h_usd": 0.41}},
        _iso(5),
    )
    widget = {"type": "4thealth.ai_usage_24h", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert result["by_feature"] is None


def test_get_widget_value_stale_true_when_field_group_collected_at_old():
    old_ts = (datetime.now(UTC) - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_snapshot(
        "s1", "summary",
        {"hygiene_score": 90, "hygiene_sweep_collected_at": old_ts},
        "2026-08-28T09:00:00Z",  # poll-time collected_at is fresh; field-group collected_at is stale
    )
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["stale"] is True


def test_get_widget_value_stale_false_when_field_group_collected_at_recent():
    recent_ts = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_snapshot(
        "s1", "summary",
        {"hygiene_score": 90, "hygiene_sweep_collected_at": recent_ts},
        "2026-08-28T09:00:00Z",
    )
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    assert get_widget_value(widget)["stale"] is False


def test_get_widget_value_no_stale_key_when_field_group_collected_at_absent():
    write_snapshot("s1", "summary", {"hygiene_score": 90}, "2026-08-28T09:00:00Z")
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1"}

    assert "stale" not in get_widget_value(widget)


def test_get_widget_value_no_stale_key_for_widget_type_without_a_field_group():
    write_snapshot("s1", "summary", {"adom_count": 4}, "2026-08-28T09:00:00Z")
    widget = {"type": "4thealth.adom_count", "source_instance": "s1"}

    assert "stale" not in get_widget_value(widget)


def test_catalog_log_volume_trend_is_a_line_chart_on_new_field():
    entry = WIDGET_CATALOG["4tlog.log_volume_trend"]
    assert entry["chart_type"] == "line"
    assert entry["field"] == "log_volume_events_per_sec"


def test_get_widget_series_log_volume_trend_charts_the_new_field():
    write_snapshot("s1", "summary", {"log_volume_events_per_sec": 812.4}, _iso(600))
    write_snapshot("s1", "summary", {"log_volume_events_per_sec": 950.0}, _iso(5))
    widget = {"type": "4tlog.log_volume_trend", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert [v for _, v in result["points"]] == [812.4, 950.0]
    assert result["delta"] == pytest.approx(137.6)


def test_get_widget_series_log_volume_trend_stale_from_log_stats_collected_at():
    old_ts = (datetime.now(UTC) - timedelta(minutes=50)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_snapshot(
        "s1", "summary",
        {"log_volume_events_per_sec": 100.0, "log_stats_collected_at": old_ts},
        # Relative, not fixed: the series is windowed to 30d, so a hard-coded
        # date silently ages out of the window.
        _iso(5),
    )
    widget = {"type": "4tlog.log_volume_trend", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["stale"] is True


def test_catalog_has_silent_devices_widget():
    entry = WIDGET_CATALOG["4tlog.silent_devices"]
    assert entry["source_system"] == "4tlog"
    assert entry["chart_type"] == "bar"
    # Sized to match the other high-attention badges (AI Usage, Log Volume
    # Trend, Rule Hygiene) rather than the standard 1x1 tile.
    assert entry["default_size"] == "2x2"


def test_get_widget_series_silent_devices_computes_bar_and_red_rag():
    write_snapshot(
        "s1", "summary",
        {"devices_logging": 38, "devices_silent": 2, "silent_device_threshold_minutes": 60},
        "2026-08-29T09:00:00Z",
    )
    widget = {"type": "4tlog.silent_devices", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {"Logging": 38, "Silent": 2}
    assert result["rag"] == "red"
    assert result["collected_at"] == "2026-08-29T09:00:00Z"


def test_get_widget_series_silent_devices_green_when_none_silent():
    write_snapshot(
        "s1", "summary", {"devices_logging": 40, "devices_silent": 0}, "2026-08-29T09:00:00Z",
    )
    widget = {"type": "4tlog.silent_devices", "source_instance": "s1"}

    assert get_widget_series(widget, "30d")["rag"] == "green"


def test_get_widget_series_silent_devices_no_data_when_absent():
    write_snapshot("s1", "summary", {"faz_targets_total": 3}, "2026-08-29T09:00:00Z")
    widget = {"type": "4tlog.silent_devices", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {}
    assert "rag" not in result


def test_get_widget_series_log_volume_trend_no_data_for_pre_tier3_snapshot():
    write_snapshot("s1", "summary", {"faz_health": "ok"}, _iso(5))
    widget = {"type": "4tlog.log_volume_trend", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["points"] == []


def test_get_widget_series_silent_devices_no_data_for_pre_tier3_snapshot():
    write_snapshot("s1", "summary", {"faz_health": "ok"}, _iso(5))
    widget = {"type": "4tlog.silent_devices", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {}
    assert "rag" not in result


# ── FortiAnalyzer Health: composed from the 3 fields 4tlog actually sends ──


def test_get_widget_value_faz_health_composes_healthy_count_and_disk_pct():
    write_snapshot(
        "s1", "summary",
        {"faz_targets_healthy": 3, "faz_targets_total": 3, "faz_disk_used_pct": 61.2},
        _iso(5),
    )
    widget = {"type": "4tlog.faz_health", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["value"] == "3/3 healthy · 61.2% disk"


def test_get_widget_value_faz_health_omits_disk_pct_when_absent():
    write_snapshot(
        "s1", "summary",
        {"faz_targets_healthy": 1, "faz_targets_total": 1},
        _iso(5),
    )
    widget = {"type": "4tlog.faz_health", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["value"] == "1/1 healthy"


def test_get_widget_value_faz_health_none_when_target_counts_absent():
    write_snapshot("s1", "summary", {"devices_logging": 5}, _iso(5))
    widget = {"type": "4tlog.faz_health", "source_instance": "s1"}

    result = get_widget_value(widget)

    assert result["value"] is None


# ── fixed_range: Total Rules / Total Managed Firewalls always chart 30d ──


def test_firewall_managed_count_and_rule_count_total_have_fixed_30d_range():
    assert WIDGET_CATALOG["4thealth.firewall_managed_count"]["fixed_range"] == "30d"
    assert WIDGET_CATALOG["4thealth.rule_count_total"]["fixed_range"] == "30d"


def test_get_widget_series_ignores_passed_range_key_for_fixed_range_widgets():
    write_snapshot("s1", "summary", {"rule_count_total": 100}, _iso(60 * 24 * 20))  # 20 days ago
    write_snapshot("s1", "summary", {"rule_count_total": 130}, _iso(5))
    widget = {"type": "4thealth.rule_count_total", "source_instance": "s1"}

    # Page-wide range is "1d", but the widget's fixed_range of 30d should win.
    result = get_widget_series(widget, "1d")

    assert [v for _, v in result["points"]] == [100, 130]


def test_get_widget_series_range_label_reflects_fixed_range_not_page_range():
    write_snapshot("s1", "summary", {"rule_count_total": 100}, _iso(5))
    widget = {"type": "4thealth.rule_count_total", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert result["range_label"] == "30d"


def test_get_widget_series_range_label_reflects_page_range_for_non_pinned_widgets():
    write_snapshot("s1", "summary", {"firewall_online_count": 5}, _iso(5))
    widget = {"type": "4thealth.firewall_online_count", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert result["range_label"] == "1d"


def test_get_widget_series_fixed_range_widget_still_excludes_points_outside_30d():
    write_snapshot("s1", "summary", {"rule_count_total": 999}, _iso(60 * 24 * 40))  # 40 days ago
    write_snapshot("s1", "summary", {"rule_count_total": 5}, _iso(10))
    widget = {"type": "4thealth.rule_count_total", "source_instance": "s1"}

    result = get_widget_series(widget, "1d")

    assert [v for _, v in result["points"]] == [5]


# ── group_by_system: dashboard section grouping ──────────────────────────


def test_group_by_system_buckets_widgets_by_source_system():
    widgets = [
        {"type": "4tlog.silent_devices", "index": 1},
        {"type": "4thealth.rule_count_total", "index": 2},
        {"type": "4tlog.log_volume_trend", "index": 3},
    ]

    sections = group_by_system(widgets)

    by_system = {s["system"]: s for s in sections}
    assert [w["index"] for w in by_system["4tlog"]["widgets"]] == [1, 3]
    assert [w["index"] for w in by_system["4thealth"]["widgets"]] == [2]


def test_group_by_system_orders_4tlog_before_4thealth():
    widgets = [
        {"type": "4thealth.rule_count_total", "index": 1},
        {"type": "4tlog.silent_devices", "index": 2},
    ]

    sections = group_by_system(widgets)

    assert [s["system"] for s in sections] == ["4tlog", "4thealth"]


def test_group_by_system_titles_4thealth_as_4thealth_plus():
    sections = group_by_system([{"type": "4thealth.rule_count_total", "index": 1}])

    assert sections[0]["title"] == "4thealth-plus"


# ── tooltip: description + current_summary ───────────────────────────────


def test_every_catalog_entry_has_a_description():
    for widget_type, entry in WIDGET_CATALOG.items():
        assert entry.get("description"), f"{widget_type} is missing a description"


def test_current_summary_for_scalar_value():
    assert _current_summary({"value": 42, "collected_at": _iso(5)}) == "Current: 42"


def test_current_summary_for_line_chart_uses_latest_point():
    data = {"chart": "line", "points": [("t1", 10), ("t2", 20)]}
    assert _current_summary(data) == "Current: 20"


def test_current_summary_for_line_chart_with_no_points_is_none():
    assert _current_summary({"chart": "line", "points": []}) is None


def test_current_summary_for_bar_chart_lists_all_bars():
    data = {"chart": "bar", "data": {"shadow": 5, "unhit": 65}}
    assert _current_summary(data) == "Current: shadow 5, unhit 65"


def test_current_summary_for_pending_widget_is_none():
    assert _current_summary({"pending": True, "value": None}) is None


def test_current_summary_for_no_data_is_none():
    assert _current_summary(None) is None


def test_annotate_with_data_includes_description_and_current_summary():
    write_snapshot("s1", "summary", {"rule_count_total": 42}, _iso(5))
    widget = {"type": "4thealth.rule_count_total", "source_instance": "s1", "size": "1x1"}

    annotated = annotate(widget, with_data=True, range_key="30d")

    assert annotated["description"] == WIDGET_CATALOG["4thealth.rule_count_total"]["description"]
    assert annotated["current_summary"] == "Current: 42"


def test_every_catalog_entry_has_a_direction():
    for widget_type, entry in WIDGET_CATALOG.items():
        assert entry["direction"] in ("higher", "lower", "none"), widget_type


def test_baselines_and_sparkline_windows_are_defined():
    assert set(BASELINES) == {"yesterday", "7d", "30d", "quarter_start"}
    assert set(SPARKLINE_WINDOWS) == {"30d", "90d", "1y"}


def test_annotate_attaches_now_and_baseline_delta_and_better():
    insert_metric_points("s1", _iso(60 * 25), {"hygiene_score": 85.0})  # ~yesterday
    insert_metric_points("s1", _iso(5), {"hygiene_score": 92.0})
    write_snapshot("s1", "summary", {"hygiene_score": 92}, _iso(5))
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1", "size": "1x1"}

    annotated = annotate(widget, with_data=True, compare_to="yesterday", sparkline="30d")

    assert annotated["data"]["now"] == 92.0
    assert annotated["data"]["baseline_delta"] == 7.0
    assert annotated["data"]["better"] is True


def test_annotate_better_is_false_when_direction_lower_and_value_increased():
    insert_metric_points("s1", _iso(60 * 25), {"pending_config_diff_count": 2.0})
    insert_metric_points("s1", _iso(5), {"pending_config_diff_count": 9.0})
    write_snapshot("s1", "summary", {"pending_config_diff_count": 9}, _iso(5))
    widget = {"type": "4thealth.pending_config_diffs", "source_instance": "s1", "size": "1x1"}

    annotated = annotate(widget, with_data=True, compare_to="yesterday", sparkline="30d")

    assert annotated["data"]["baseline_delta"] == 7.0
    assert annotated["data"]["better"] is False


def test_annotate_better_is_none_when_direction_is_none():
    insert_metric_points("s1", _iso(60 * 25), {"rule_count_total": 40.0})
    insert_metric_points("s1", _iso(5), {"rule_count_total": 45.0})
    write_snapshot("s1", "summary", {"rule_count_total": 45}, _iso(5))
    widget = {"type": "4thealth.rule_count_total", "source_instance": "s1", "size": "1x1"}

    annotated = annotate(widget, with_data=True, compare_to="yesterday", sparkline="30d")

    assert annotated["data"]["baseline_delta"] == 5.0
    assert annotated["data"]["better"] is None


def test_annotate_now_and_baseline_delta_are_none_without_metric_points():
    write_snapshot("s1", "summary", {"hygiene_score": 92}, _iso(5))
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1", "size": "1x1"}

    annotated = annotate(widget, with_data=True)

    assert annotated["data"]["now"] is None
    assert annotated["data"]["baseline_delta"] is None
    assert annotated["data"]["better"] is None


def test_annotate_attaches_downsampled_series():
    for minutes_ago in range(200, 0, -10):
        insert_metric_points("s1", _iso(minutes_ago), {"hygiene_score": 90.0})
    write_snapshot("s1", "summary", {"hygiene_score": 90}, _iso(1))
    widget = {"type": "4thealth.hygiene_score", "source_instance": "s1", "size": "1x1"}

    annotated = annotate(widget, with_data=True, sparkline="30d")

    series = annotated["data"]["series"]
    assert len(series) <= 120
    assert all(set(p) == {"ts", "value"} for p in series)


def test_annotate_baseline_delta_uses_metric_key_override_for_derived_widgets():
    insert_metric_points("s1", _iso(60 * 25), {"fleet_availability_pct": 70.0})
    insert_metric_points("s1", _iso(5), {"fleet_availability_pct": 90.0})
    write_snapshot(
        "s1",
        "summary",
        {"firewall_online_count": 9, "firewall_managed_count": 10},
        _iso(5),
    )
    widget = {"type": "4thealth.fleet_availability", "source_instance": "s1", "size": "1x1"}

    annotated = annotate(widget, with_data=True, compare_to="yesterday")

    assert annotated["data"]["now"] == 90.0
    assert annotated["data"]["baseline_delta"] == 20.0
    assert annotated["data"]["better"] is True


# --- schema_version 1/2 freshness acceptance (_freshness_collected_at / _is_stale) ---


def test_is_stale_schema_v1_regression_fresh():
    """No schema_version / freshness key at all -- exactly today's v1 lookup."""
    value = {"hygiene_sweep_collected_at": _iso(5)}
    assert _is_stale(value, "4thealth.hygiene_score") is False


def test_is_stale_schema_v1_regression_stale():
    value = {"hygiene_sweep_collected_at": _iso(200)}
    assert _is_stale(value, "4thealth.hygiene_score") is True


def test_is_stale_schema_v1_regression_device_review_special_case():
    """Regression: device_review_posture's special-cased nested lookup is unchanged."""
    value = {"device_review": {"collected_at": _iso(5)}}
    assert _is_stale(value, "4thealth.device_review_posture") is False

    stale_value = {"device_review": {"collected_at": _iso(3000)}}
    assert _is_stale(stale_value, "4thealth.device_review_posture") is True


def test_freshness_collected_at_uses_v2_freshness_map_when_present():
    """The v2 path is actually read, not an accidental v1 fallback: the
    top-level key of the same name is absent, so a fresh result only
    happens if freshness["hygiene_sweep_collected_at"] was consulted."""
    value = {
        "schema_version": 2,
        "freshness": {"hygiene_sweep_collected_at": _iso(5)},
    }
    assert _freshness_collected_at(value, "hygiene_sweep_collected_at") == value["freshness"]["hygiene_sweep_collected_at"]
    assert _is_stale(value, "4thealth.hygiene_score") is False


def test_is_stale_schema_v2_freshness_map_makes_stale_widget_fresh():
    # Top-level key (v1 shape) says stale; freshness map (v2 shape) says fresh.
    # Only a real read of the freshness map should report "not stale" here.
    value = {
        "schema_version": 2,
        "hygiene_sweep_collected_at": _iso(3000),
        "freshness": {"hygiene_sweep_collected_at": _iso(5)},
    }
    assert _is_stale(value, "4thealth.hygiene_score") is False


def test_freshness_collected_at_v2_tries_bare_group_name_key():
    """Sibling repos may key the freshness map by the bare group name rather
    than repeating the "_collected_at" suffix."""
    value = {
        "schema_version": 2,
        "freshness": {"hygiene_sweep": _iso(5)},
    }
    assert _freshness_collected_at(value, "hygiene_sweep_collected_at") == value["freshness"]["hygiene_sweep"]
    assert _is_stale(value, "4thealth.hygiene_score") is False


def test_freshness_collected_at_v2_missing_key_falls_back_to_v1_payload():
    value = {
        "schema_version": 2,
        "freshness": {"device_sweep_collected_at": _iso(5)},
        "hygiene_sweep_collected_at": _iso(200),
    }
    # freshness map has no hygiene_sweep_collected_at / hygiene_sweep entry --
    # fall back to the v1 top-level key.
    assert _freshness_collected_at(value, "hygiene_sweep_collected_at") == value["hygiene_sweep_collected_at"]
    assert _is_stale(value, "4thealth.hygiene_score") is True


def test_freshness_collected_at_freshness_not_a_dict_falls_back_to_v1():
    value = {
        "schema_version": 2,
        "freshness": "not-a-dict",
        "hygiene_sweep_collected_at": _iso(5),
    }
    assert _freshness_collected_at(value, "hygiene_sweep_collected_at") == value["hygiene_sweep_collected_at"]
    assert _is_stale(value, "4thealth.hygiene_score") is False


def test_freshness_collected_at_schema_version_not_2_falls_back_to_v1():
    value = {
        "schema_version": 1,
        "freshness": {"hygiene_sweep_collected_at": _iso(3000)},
        "hygiene_sweep_collected_at": _iso(5),
    }
    # schema_version isn't 2 -- the freshness map (even though present and
    # containing the key) must be ignored entirely.
    assert _freshness_collected_at(value, "hygiene_sweep_collected_at") == value["hygiene_sweep_collected_at"]
    assert _is_stale(value, "4thealth.hygiene_score") is False


def test_freshness_collected_at_device_review_v2_bare_key_in_freshness_map():
    value = {
        "schema_version": 2,
        "freshness": {"device_review": _iso(5)},
    }
    assert _freshness_collected_at(value, "device_review") == value["freshness"]["device_review"]
    assert _is_stale(value, "4thealth.device_review_posture") is False


def test_freshness_collected_at_never_raises_on_malformed_input():
    assert _freshness_collected_at({}, "hygiene_sweep_collected_at") is None
    assert _freshness_collected_at({"schema_version": 2}, "hygiene_sweep_collected_at") is None
    assert _freshness_collected_at({"schema_version": 2, "freshness": None}, "hygiene_sweep_collected_at") is None
    assert _freshness_collected_at({"schema_version": 2, "freshness": {}}, "device_review") is None


def test_catalog_has_license_status_widget():
    entry = WIDGET_CATALOG["4thealth.license_status"]
    assert entry["source_system"] == "4thealth"
    assert entry["chart_type"] == "bar"
    assert entry["field"] == "license_status"
    assert entry["metric_key"] == "license_status.devices_expired"


def test_get_widget_series_license_status_computes_bar_and_red_rag():
    write_snapshot(
        "s1", "summary",
        {
            "license_status": {
                "devices_licensed": 40,
                "devices_expired": 2,
                "devices_unknown": 1,
                "details": [],
                "collected_at": "2026-09-16T03:00:00Z",
            }
        },
        "2026-09-16T09:00:00Z",
    )
    widget = {"type": "4thealth.license_status", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {"Licensed": 40, "Expired": 2, "Unknown": 1}
    assert result["collected_at"] == "2026-09-16T09:00:00Z"
    assert result["rag"] == "red"


def test_get_widget_series_license_status_green_when_none_expired():
    write_snapshot(
        "s1", "summary",
        {
            "license_status": {
                "devices_licensed": 40,
                "devices_expired": 0,
                "devices_unknown": 0,
                "details": [],
                "collected_at": "2026-09-16T03:00:00Z",
            }
        },
        "2026-09-16T09:00:00Z",
    )
    widget = {"type": "4thealth.license_status", "source_instance": "s1"}

    assert get_widget_series(widget, "30d")["rag"] == "green"


def test_get_widget_series_license_status_no_data_when_absent():
    write_snapshot("s1", "summary", {"hygiene_score": 90}, "2026-09-16T09:00:00Z")
    widget = {"type": "4thealth.license_status", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {}
    assert "rag" not in result


def test_get_widget_series_license_status_no_data_paths_share_one_shape():
    never_polled = get_widget_series(
        {"type": "4thealth.license_status", "source_instance": "unpolled"}, "30d"
    )
    write_snapshot("s1", "summary", {"hygiene_score": 90}, "2026-09-16T09:00:00Z")
    rollup_absent = get_widget_series(
        {"type": "4thealth.license_status", "source_instance": "s1"}, "30d"
    )

    expected = {"chart", "data", "collected_at"}
    assert set(never_polled) == expected
    assert set(rollup_absent) == expected


def test_is_stale_license_status_uses_collected_at():
    # 3000 min ago exceeds the 2880-minute (48h) daily-sweep threshold --
    # same fresh/stale minute values as the analogous device_review
    # regression test (test_is_stale_schema_v1_regression_device_review_special_case).
    value = {"license_status": {"collected_at": _iso(3000)}}
    assert _is_stale(value, "4thealth.license_status") is True

    value_fresh = {"license_status": {"collected_at": _iso(5)}}
    assert _is_stale(value_fresh, "4thealth.license_status") is False


def test_catalog_has_license_expiring_soon_widget():
    entry = WIDGET_CATALOG["4thealth.license_expiring_soon"]
    assert entry["source_system"] == "4thealth"
    assert entry["chart_type"] == "bar"
    assert entry["field"] == "license_status"
    assert entry["metric_key"] == "license_status.devices_expiring_30"


def test_get_widget_series_license_expiring_soon_computes_exclusive_buckets():
    write_snapshot(
        "s1", "summary",
        {
            "license_status": {
                "devices_expiring_30": 2,
                "devices_expiring_60": 5,
                "devices_expiring_90": 9,
                "expiring_soon": [],
                "collected_at": "2026-09-16T03:00:00Z",
            }
        },
        "2026-09-16T09:00:00Z",
    )
    widget = {"type": "4thealth.license_expiring_soon", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {"≤30 days": 2, "31–60 days": 3, "61–90 days": 4}
    assert result["collected_at"] == "2026-09-16T09:00:00Z"
    assert result["rag"] == "amber"


def test_get_widget_series_license_expiring_soon_green_when_none_expiring():
    write_snapshot(
        "s1", "summary",
        {
            "license_status": {
                "devices_expiring_30": 0,
                "devices_expiring_60": 0,
                "devices_expiring_90": 0,
                "expiring_soon": [],
                "collected_at": "2026-09-16T03:00:00Z",
            }
        },
        "2026-09-16T09:00:00Z",
    )
    widget = {"type": "4thealth.license_expiring_soon", "source_instance": "s1"}

    assert get_widget_series(widget, "30d")["rag"] == "green"


def test_get_widget_series_license_expiring_soon_red_when_many_within_30_days():
    write_snapshot(
        "s1", "summary",
        {
            "license_status": {
                "devices_expiring_30": 4,
                "devices_expiring_60": 4,
                "devices_expiring_90": 4,
                "expiring_soon": [],
                "collected_at": "2026-09-16T03:00:00Z",
            }
        },
        "2026-09-16T09:00:00Z",
    )
    widget = {"type": "4thealth.license_expiring_soon", "source_instance": "s1"}

    assert get_widget_series(widget, "30d")["rag"] == "red"


def test_get_widget_series_license_expiring_soon_no_data_when_absent():
    write_snapshot("s1", "summary", {"hygiene_score": 90}, "2026-09-16T09:00:00Z")
    widget = {"type": "4thealth.license_expiring_soon", "source_instance": "s1"}

    result = get_widget_series(widget, "30d")

    assert result["data"] == {}
    assert "rag" not in result


def test_is_stale_license_expiring_soon_uses_collected_at():
    value = {"license_status": {"collected_at": _iso(3000)}}
    assert _is_stale(value, "4thealth.license_expiring_soon") is True

    value_fresh = {"license_status": {"collected_at": _iso(5)}}
    assert _is_stale(value_fresh, "4thealth.license_expiring_soon") is False


# ── chkHealth and f5Health feeds ──────────────────────────────────────────────

_CHK_PAYLOAD = {
    "schema_version": 2,
    "system": "chkhealth",
    "gateways_total": 14,
    "gateway_sic_ok_pct": 92.9,
    "pending_install_count": 2,
    "domain_count": 3,
    "rule_count_total": 29,
    "version_breakdown": {"R81.20": {"count": 7, "eol": False}, "R82": {"count": 4, "eol": False}},
    "rule_hygiene": {"rule_findings_total": 11, "jobs_reporting": 2},
}

_F5_PAYLOAD = {
    "schema_version": 2,
    "system": "f5health",
    "devices_total": 4,
    "device_availability_pct": 75.0,
    "devices_by_level": {"ok": 0, "warn": 2, "crit": 1, "unknown": 1},
    "virtuals_down": 1,
    "pool_members_down": 3,
    "certs_expiring": {
        "expired": 0, "crit": 1, "warn": 2, "notice": 3,
        "crit_days": 14, "warn_days": 30, "notice_days": 60,
    },
    "certs_needing_action": 1,
    "advisories": {"open_advisories": 2, "devices_affected": 1},
    "ha": {"failover_status": {"ACTIVE": 2}, "devices_sync_issue": 0},
    "version_breakdown": {"17.1.1.3": {"count": 2, "eol": False}},
}


def test_catalog_has_chkhealth_and_f5health_widgets():
    chk = {t for t, e in WIDGET_CATALOG.items() if e["source_system"] == "chkhealth"}
    f5 = {t for t, e in WIDGET_CATALOG.items() if e["source_system"] == "f5health"}
    assert "chkhealth.gateway_sic_ok" in chk
    assert "chkhealth.version_breakdown" in chk
    assert "f5health.device_availability" in f5
    assert "f5health.cert_expiry" in f5


def test_chkhealth_sic_widget_value_and_rag():
    write_snapshot("chk", "summary", _CHK_PAYLOAD, "2026-12-13T10:00:00Z")
    result = get_widget_value({"type": "chkhealth.gateway_sic_ok", "source_instance": "chk"})
    assert result["value"] == 92.9
    assert result["rag"] == "amber"


def test_chkhealth_rule_findings_reads_nested_value_key():
    write_snapshot("chk", "summary", _CHK_PAYLOAD, "2026-12-13T10:00:00Z")
    result = get_widget_value({"type": "chkhealth.rule_findings", "source_instance": "chk"})
    assert result["value"] == 11


def test_value_key_missing_parent_reads_as_none():
    write_snapshot("chk", "summary", {"rule_hygiene": None}, "2026-12-13T10:00:00Z")
    result = get_widget_value({"type": "chkhealth.rule_findings", "source_instance": "chk"})
    assert result["value"] is None


def test_f5health_advisory_and_sync_widgets_read_nested_values():
    write_snapshot("f5", "summary", _F5_PAYLOAD, "2026-12-13T10:00:00Z")
    advisory = get_widget_value({"type": "f5health.advisory_devices", "source_instance": "f5"})
    sync = get_widget_value({"type": "f5health.ha_sync_issues", "source_instance": "f5"})
    assert advisory["value"] == 1
    assert advisory["rag"] == "red"
    assert sync["value"] == 0
    assert sync["rag"] == "green"


def test_chkhealth_version_breakdown_bar_uses_version_shape():
    write_snapshot("chk", "summary", _CHK_PAYLOAD, "2026-12-13T10:00:00Z")
    result = get_widget_series({"type": "chkhealth.version_breakdown", "source_instance": "chk"}, "1d")
    assert result["chart"] == "bar"
    assert result["data"] == {"R81.20": 7, "R82": 4}
    assert result["eol_versions"] == []


def test_f5health_version_breakdown_empty_bar_keeps_eol_key():
    sources_module.add_source(id="f5", system="f5health", name="F5", base_url="https://f5", token="t")
    result = get_widget_series({"type": "f5health.version_breakdown", "source_instance": "f5"}, "1d")
    assert result["data"] == {}
    assert result["eol_versions"] == []


def test_f5health_device_health_bar_labels_and_rag():
    write_snapshot("f5", "summary", _F5_PAYLOAD, "2026-12-13T10:00:00Z")
    result = get_widget_series({"type": "f5health.device_health", "source_instance": "f5"}, "1d")
    assert result["data"] == {"Healthy": 0, "Warning": 2, "Critical": 1, "Unknown": 1}
    assert result["rag"] == "red"


def test_f5health_device_health_amber_when_only_warnings():
    payload = dict(_F5_PAYLOAD, devices_by_level={"ok": 2, "warn": 1, "crit": 0, "unknown": 0})
    write_snapshot("f5", "summary", payload, "2026-12-13T10:00:00Z")
    result = get_widget_series({"type": "f5health.device_health", "source_instance": "f5"}, "1d")
    assert result["rag"] == "amber"


def test_f5health_cert_expiry_bar_uses_threshold_labels():
    write_snapshot("f5", "summary", _F5_PAYLOAD, "2026-12-13T10:00:00Z")
    result = get_widget_series({"type": "f5health.cert_expiry", "source_instance": "f5"}, "1d")
    assert result["data"] == {"Expired": 0, "≤14 days": 1, "≤30 days": 2, "≤60 days": 3}
    assert result["rag"] == "red"


def test_f5health_cert_expiry_ignores_non_numeric_counts():
    payload = dict(_F5_PAYLOAD, certs_expiring={"expired": "x", "crit": None, "warn": True, "notice": 0})
    write_snapshot("f5", "summary", payload, "2026-12-13T10:00:00Z")
    result = get_widget_series({"type": "f5health.cert_expiry", "source_instance": "f5"}, "1d")
    assert result["data"] == {"Expired": 0, "Critical": 0, "Warning": 0, "Notice": 0}
    assert result["rag"] == "green"


def test_f5health_bar_widgets_empty_without_their_field():
    write_snapshot("f5", "summary", {"devices_total": 4}, "2026-12-13T10:00:00Z")
    for widget_type in ("f5health.device_health", "f5health.cert_expiry"):
        result = get_widget_series({"type": widget_type, "source_instance": "f5"}, "1d")
        assert result["data"] == {}


def test_chkhealth_stale_when_gateway_status_freshness_is_old():
    payload = dict(_CHK_PAYLOAD, freshness={"gateway_status": _iso(200)})
    write_snapshot("chk", "summary", payload, _iso(1))
    result = get_widget_value({"type": "chkhealth.pending_installs", "source_instance": "chk"})
    assert result["stale"] is True


def test_f5health_fresh_when_poll_is_recent():
    payload = dict(_F5_PAYLOAD, freshness={"poll": _iso(5)})
    write_snapshot("f5", "summary", payload, _iso(1))
    result = get_widget_value({"type": "f5health.virtuals_down", "source_instance": "f5"})
    assert result["stale"] is False


def test_default_layout_skips_chkhealth_rule_findings_until_present():
    sources_module.add_source(id="chk", system="chkhealth", name="C", base_url="https://c", token="t")
    write_snapshot("chk", "summary", dict(_CHK_PAYLOAD, rule_hygiene=None), "2026-12-13T10:00:00Z")
    types = {w["type"] for w in default_layout()}
    assert "chkhealth.gateway_sic_ok" in types
    assert "chkhealth.rule_findings" not in types

    write_snapshot("chk", "summary", _CHK_PAYLOAD, "2026-12-13T11:00:00Z")
    assert "chkhealth.rule_findings" in {w["type"] for w in default_layout()}
