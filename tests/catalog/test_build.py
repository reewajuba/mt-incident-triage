"""Phase 0 done-criterion: five operations resolve through the chain."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from triage.catalog import Catalog, Workspace, build_catalog
from triage.catalog.models import OperationEntry, TriggerRow


def test_full_chain_single_template(fixture_catalog: Catalog) -> None:
    e = fixture_catalog.lookup("updateProfile")
    assert e is not None
    assert e.graphql is not None
    assert e.graphql.kind == "Mutation"
    assert e.graphql.file.endswith("project/project.graphql")
    assert e.raw_routing_key == "audit.raw.updateProfile"
    assert e.enricher is not None
    assert e.enricher.file.endswith("publish-project.enricher.ts")
    assert e.routing_keys == ["user.profile.updated"]
    assert [t.trigger_code for t in e.triggers] == ["U-1"]
    assert [t.template_key for t in e.templates] == ["notifUserProfileUpdated"]
    assert e.chain_complete


def test_trigger_rows_carry_the_channels_their_seed_enables(fixture_catalog: Catalog) -> None:
    # Flags as in mt-notification-service's trigger-registry.seed.data.ts.
    rows = {r.trigger_code: r for e in fixture_catalog.operations.values() for r in e.triggers}
    rows |= {r.trigger_code: r for r in fixture_catalog.unrouted_triggers}

    assert (rows["U-1"].email, rows["U-1"].in_app, rows["U-1"].push) == (True, False, False)
    assert (rows["P-1"].email, rows["P-1"].in_app) == (True, True)
    assert (rows["Z-1"].email, rows["Z-1"].in_app, rows["Z-1"].template_keys) == (False, True, [])


def test_full_chain_multiple_templates_and_states(fixture_catalog: Catalog) -> None:
    e = fixture_catalog.lookup("publishProject")
    assert e is not None
    assert e.routing_keys == ["project.published", "project.publish.failed"]
    assert [t.trigger_code for t in e.triggers] == ["P-1"]
    assert e.triggers[0].template_keys == [
        "notifProjectPublishedOwner",
        "notifProjectPublishedViewer",
    ]
    assert [t.template_key for t in e.templates] == [
        "notifProjectPublishedOwner",
        "notifProjectPublishedViewer",
    ]


def test_enriched_but_no_trigger(fixture_catalog: Catalog) -> None:
    e = fixture_catalog.lookup("createPrivateTags")
    assert e is not None
    assert e.graphql is not None
    assert e.graphql.line == 13
    assert e.enricher is not None
    assert e.enricher.states == ["success"]
    assert e.routing_keys == ["user.tag.created"]
    assert e.triggers == []
    assert not e.chain_complete


def test_graphql_only_operation(fixture_catalog: Catalog) -> None:
    e = fixture_catalog.lookup("ghostOperation")
    assert e is not None
    assert e.graphql is not None
    assert e.enricher is None
    assert e.routing_keys == []


def test_enricher_without_graphql_definition(fixture_catalog: Catalog) -> None:
    """Scheduler and Auth0 operations never appear in the GraphQL schema."""
    e = fixture_catalog.lookup("quarterlyReportingMissed")
    assert e is not None
    assert e.graphql is None
    assert [t.trigger_code for t in e.triggers] == ["R-9"]
    # The template key exists in the registry but not in the emailer map.
    assert e.templates == []


def test_query_fields_are_recorded_as_queries(fixture_catalog: Catalog) -> None:
    e = fixture_catalog.lookup("privateTags")
    assert e is not None
    assert e.graphql is not None
    assert e.graphql.kind == "Query"


def test_unrouted_triggers_are_reported(fixture_catalog: Catalog) -> None:
    assert [t.trigger_code for t in fixture_catalog.unrouted_triggers] == ["Z-1"]


def test_by_routing_key(fixture_catalog: Catalog) -> None:
    assert [e.operation for e in fixture_catalog.by_routing_key("project.published")] == [
        "publishProject"
    ]


def test_round_trip(fixture_catalog: Catalog, tmp_path: Path) -> None:
    target = tmp_path / "catalog.json"
    fixture_catalog.save(target)
    loaded = Catalog.load(target)
    assert loaded.operations.keys() == fixture_catalog.operations.keys()
    assert loaded.lookup("publishProject") == fixture_catalog.lookup("publishProject")


def test_fresh_catalog_has_no_staleness_warning(fixture_catalog: Catalog) -> None:
    assert fixture_catalog.staleness_warning(now=fixture_catalog.built_at) is None


def test_old_catalog_warns_with_age(fixture_catalog: Catalog) -> None:
    later = fixture_catalog.built_at + timedelta(days=8)

    warning = fixture_catalog.staleness_warning(now=later)

    assert warning is not None
    assert "8 days ago" in warning
    assert "triage catalog build" in warning


def test_modified_contract_file_triggers_staleness_warning(tmp_path: Path) -> None:
    contract = tmp_path / "mt-notification-service" / "seed.ts"
    contract.parent.mkdir(parents=True)
    contract.write_text("seed", encoding="utf-8")
    built = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    later = built + timedelta(minutes=5)
    os.utime(contract, (later.timestamp(), later.timestamp()))
    cat = Catalog(
        built_at=built,
        group="mtf-nextgen",
        root=tmp_path,
        operations={
            "op": OperationEntry(
                operation="op",
                triggers=[
                    TriggerRow(
                        trigger_code="T-1",
                        event_code="ev",
                        routing_key="rk",
                        file="mt-notification-service/seed.ts",
                        line=1,
                    ),
                ],
            ),
        },
    )

    warning = cat.staleness_warning(now=later)

    assert warning is not None
    assert "1 contract file(s) changed" in warning
    assert "triage catalog build" in warning


REAL_WORKSPACE = Path(__file__).parents[2] / "workspace.yaml"


@pytest.mark.skipif(
    not REAL_WORKSPACE.is_file() or not Workspace.load(REAL_WORKSPACE).root.is_dir(),
    reason="platform folder not present on this machine",
)
def test_real_workspace_create_private_tags() -> None:
    cat = build_catalog(Workspace.load(REAL_WORKSPACE))
    e = cat.lookup("createPrivateTags")
    assert e is not None
    assert e.graphql is not None
    assert e.graphql.file.endswith("privateTag/privateTag.graphql")
    assert e.enricher is not None
    assert e.enricher.file.endswith("create-private-tags.enricher.ts")
    assert e.routing_keys == ["user.tag.created"]
    assert len(cat.operations) > 200
