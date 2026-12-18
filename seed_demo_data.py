#!/usr/bin/env python3
"""Populate config/ and metrics.db with fake data for visual QA.

Run with: python seed_demo_data.py
Then: docker compose up --build, and log in at http://localhost:8200
with DEMO_USERNAME / DEMO_PASSWORD (defined below and in docs/setup.md).

Writes metrics snapshots directly — no network calls, no real source
systems required.
"""

from __future__ import annotations

from datetime import UTC, datetime

import app.groups as groups_module
import app.sources as sources_module
import manage_users
from app.atomic_io import atomic_write_json
from app.config_paths import bootstrap_config
from app.layouts import save_layout
from app.metrics_db import init_db, write_snapshot
from app.widgets import WIDGET_CATALOG

DEMO_USERNAME = "demo"
DEMO_PASSWORD = "demo-password-123"

_DEMO_SOURCES = [
    {
        "id": "demo-4thealth",
        "system": "4thealth",
        "name": "Demo — 4thealth (HQ)",
        "base_url": "https://demo-4thealth.invalid:8100",
    },
    {
        "id": "demo-4tlog",
        "system": "4tlog",
        "name": "Demo — 4tlog (HQ)",
        "base_url": "https://demo-4tlog.invalid:8100",
    },
    {
        "id": "demo-chkhealth",
        "system": "chkhealth",
        "name": "Demo — chkHealth (HQ)",
        "base_url": "https://demo-chkhealth.invalid:8443",
    },
    {
        "id": "demo-f5health",
        "system": "f5health",
        "name": "Demo — f5Health (HQ)",
        "base_url": "https://demo-f5health.invalid:8000",
    },
]

# Layout source per catalog system; anything else (4texecutive's own host
# metrics) keeps the demo-4tlog source it has always used.
_DEMO_SOURCE_BY_SYSTEM = {source["system"]: source["id"] for source in _DEMO_SOURCES}

_SIZE_CYCLE = ["1x1", "2x1", "2x2"]


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_DEMO_SNAPSHOT_VALUES = {
    "demo-4thealth": {
        "hygiene_score": 94,
        "version_compliance_pct": 88,
        "pending_config_diff_count": 3,
        "last_backup_status": "OK — 2026-08-23T02:00:00Z",
        "firewall_online_count": 12,
    },
    "demo-4tlog": {
        "faz_health": "Healthy (2 of 2 targets up)",
        "log_volume_events_per_sec": 812.4,
        "devices_logging": 38,
        "devices_silent": 2,
        "silent_device_threshold_minutes": 60,
        "log_stats_collected_at": _now_iso(),
    },
    # Shapes match chkHealth's /external/api/executive/summary (schema 2);
    # names are made up, like chkHealth's own demo mode.
    "demo-chkhealth": {
        "schema_version": 2,
        "system": "chkhealth",
        "gateways_total": 14,
        "gateways_communicating": 13,
        "gateways_sic_unknown": 0,
        "gateway_sic_ok_pct": 92.9,
        "pending_install_count": 2,
        "sic_problems": [{"gateway": "DEMO-INET-CL01", "unit": "demo-inet-fw01b", "sic_state": "lost"}],
        "pending_installs": ["DEMO-BR-GW01", "DEMO-DC-CL01"],
        "domain_count": 3,
        "rule_count_total": 29,
        "version_breakdown": {
            "R81.10": {"count": 3, "eol": False},
            "R81.20": {"count": 7, "eol": False},
            "R82": {"count": 4, "eol": False},
        },
        "rule_hygiene": {"rule_findings_total": 11, "jobs_reporting": 2, "collected_at": _now_iso()},
        "infra": [
            {
                "label": "DEMO-MDS01",
                "hostname": "DEMO-MDS01",
                "role": "Multi-Domain Server",
                "status": "green",
                "state": "healthy",
                "ha_role": "primary",
                "cpu": 23,
                "mem": 61,
                "disk_pct": None,
                "version": "R82",
            }
        ],
        "freshness": {
            "gateway_status": _now_iso(),
            "version_breakdown": _now_iso(),
            "rule_count": _now_iso(),
            "rule_hygiene": _now_iso(),
            "infra": _now_iso(),
        },
    },
    # Shapes match f5Health's /external/api/executive/summary (schema 2).
    "demo-f5health": {
        "schema_version": 2,
        "system": "f5health",
        "devices_total": 4,
        "devices_reachable": 3,
        "device_availability_pct": 75.0,
        "devices_by_level": {"ok": 0, "warn": 2, "crit": 2, "unknown": 0},
        "virtuals_total": 8,
        "virtuals_down": 1,
        "pools_total": 6,
        "pools_down": 1,
        "pool_members_down": 3,
        "certs_expiring": {
            "expired": 0,
            "crit": 1,
            "warn": 1,
            "notice": 2,
            "crit_days": 14,
            "warn_days": 30,
            "notice_days": 60,
        },
        "certs_needing_action": 1,
        "advisories": {
            "open_advisories": 2,
            "critical_advisories": 1,
            "devices_affected": 1,
            "devices_critical": 1,
        },
        "ha": {"failover_status": {"ACTIVE": 2, "STANDBY": 1}, "devices_sync_issue": 1},
        "version_breakdown": {
            "17.1.1.3": {"count": 2, "eol": False},
            "17.5.0": {"count": 1, "eol": False},
        },
        "attention": [{"device": "demo-bigip-02", "level": "crit", "reasons": ["Unreachable"]}],
        "freshness": {"poll": _now_iso()},
    },
}


def seed() -> None:
    bootstrap_config()
    init_db()

    if DEMO_USERNAME not in manage_users.list_users():
        manage_users.create_user(DEMO_USERNAME, DEMO_PASSWORD)

    atomic_write_json(
        groups_module.GROUPS_PATH,
        {
            "demo": {
                "members": [DEMO_USERNAME],
                "allowed_tabs": ["dashboard", "admin"],
            }
        },
    )

    for demo_source in _DEMO_SOURCES:
        if sources_module.get_source(demo_source["id"]) is None:
            sources_module.add_source(
                id=demo_source["id"],
                system=demo_source["system"],
                name=demo_source["name"],
                base_url=demo_source["base_url"],
                token="demo-token-not-a-real-secret",
                enabled=False,  # demo hosts don't exist; avoid noisy failed polls
            )
        write_snapshot(
            demo_source["id"], "summary", _DEMO_SNAPSHOT_VALUES[demo_source["id"]], _now_iso()
        )

    layout = []
    for index, (widget_type, entry) in enumerate(WIDGET_CATALOG.items()):
        source_id = _DEMO_SOURCE_BY_SYSTEM.get(entry["source_system"], "demo-4tlog")
        layout.append(
            {
                "type": widget_type,
                "source_instance": source_id,
                "size": _SIZE_CYCLE[index % len(_SIZE_CYCLE)],
                "date_range": "30d",
            }
        )
    save_layout(DEMO_USERNAME, layout)

    # The demo password is a fixed value kept in this file (DEMO_PASSWORD) and
    # in docs/setup.md; it isn't echoed to the console or to container logs.
    print(
        f"Seeded demo data. Log in as {DEMO_USERNAME!r} with the demo password "
        "(DEMO_PASSWORD in seed_demo_data.py; also in docs/setup.md)."
    )


if __name__ == "__main__":
    seed()
