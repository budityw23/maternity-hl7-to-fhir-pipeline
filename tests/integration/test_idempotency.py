"""Check stored resource counts after replaying a single message."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from app.main import app

from .fake_hapi import FakeHapi

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ADT = ("/fhir/Patient", "adt_a01_payload.json")
ORM = ("/fhir/Encounter", "orm_o01_payload.json")
ORU = ("/fhir/Observation/bundle", "oru_r01_payload.json")


def load(message):
    return json.loads((FIXTURES / message[1]).read_text(encoding="utf-8"))


async def send(
    client: httpx.AsyncClient, message: tuple[str, str], payload=None
) -> None:
    response = await client.post(
        message[0], json=payload if payload is not None else load(message)
    )
    assert response.status_code == 200, response.text


@pytest_asyncio.fixture
async def empty_pipeline() -> AsyncIterator[tuple[httpx.AsyncClient, FakeHapi]]:
    hapi = FakeHapi()
    async with app.router.lifespan_context(app):
        await app.state.http_client.aclose()
        app.state.http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(hapi.handle)
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client, hapi


@pytest_asyncio.fixture
async def pipeline(empty_pipeline):
    client, hapi = empty_pipeline
    for message in (ADT, ORM, ORU):
        await send(client, message)
    return client, hapi


@pytest.mark.asyncio
async def test_resent_oru_keeps_three_observations(pipeline):
    client, hapi = pipeline
    await send(client, ORU)
    assert hapi.count("Observation") == 3


@pytest.mark.asyncio
async def test_resent_adt_keeps_one_condition(pipeline):
    client, hapi = pipeline
    await send(client, ADT)
    assert hapi.count("Condition") == 1


@pytest.mark.asyncio
async def test_resent_adt_keeps_one_patient(pipeline):
    client, hapi = pipeline
    await send(client, ADT)
    assert hapi.count("Patient") == 1


@pytest.mark.asyncio
async def test_resent_orm_keeps_one_encounter(pipeline):
    client, hapi = pipeline
    await send(client, ORM)
    assert hapi.count("Encounter") == 1


def weight(hapi):
    return next(
        obs
        for obs in hapi.resources["Observation"].values()
        if obs["code"]["coding"][0]["code"] == "29463-7"
    )


def correction():
    payload = load(ORU)
    payload["messageDatetime"] = "20260420113000"
    item = next(item for item in payload["observations"] if item["code"] == "29463-7")
    item.update(value=69.5, status="C")
    return payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "replay_original", [False, True], ids=["correction", "stale-replay"]
)
async def test_corrected_weight_keeps_id(pipeline, replay_original):
    client, hapi = pipeline
    original_id = weight(hapi)["id"]
    await send(client, ORU, correction())
    if replay_original:
        # HAPI may return the same instant in UTC instead of the profile offset.
        stored = weight(hapi)
        instant = datetime.fromisoformat(stored["issued"])
        stored["issued"] = instant.astimezone(UTC).isoformat().replace("+00:00", "Z")
        response = await client.post(ORU[0], json=load(ORU))
        assert response.status_code == 200
        assert original_id in response.json()["observationIds"]
    assert hapi.count("Observation") == 3
    stored = weight(hapi)
    assert stored["id"] == original_id
    assert stored["valueQuantity"]["value"] == 69.5
    assert stored["status"] == "corrected"


@pytest.mark.asyncio
async def test_other_order_preserves_both_sets(pipeline):
    client, hapi = pipeline
    await send(client, ORU, dict(load(ORU), orderNumber="ORD0002"))
    assert hapi.count("Observation") == 6


@pytest.mark.asyncio
async def test_missing_order_and_time_creates_new_results(empty_pipeline):
    client, hapi = empty_pipeline
    await send(client, ADT)
    await send(client, ORM)
    payload = load(ORU)
    del payload["orderNumber"]
    for item in payload["observations"]:
        del item["observationDatetime"]
    for _ in range(2):
        await send(client, ORU, payload)
    assert hapi.count("Observation") == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("sub_ids", [("A", "B"), ("", "")], ids=["twins", "same-key"])
async def test_repeated_heart_rates_survive_replay(empty_pipeline, sub_ids):
    client, hapi = empty_pipeline
    await send(client, ADT)
    await send(client, ORM)
    payload = load(ORU)
    heart = next(item for item in payload["observations"] if item["code"] == "55283-6")
    payload["observations"] = [
        dict(heart, subId=sub_ids[0]),
        dict(heart, subId=sub_ids[1], setId=5, value=152),
    ]
    await send(client, ORU, payload)
    records = hapi.resources["Observation"]
    original = {key: obs["valueQuantity"]["value"] for key, obs in records.items()}
    assert sorted(original.values()) == [145, 152]
    if sub_ids[0]:
        # A named sub-ID should follow the result even when OBX order changes.
        payload["observations"].reverse()
    await send(client, ORU, payload)
    assert {
        key: obs["valueQuantity"]["value"] for key, obs in records.items()
    } == original


@pytest.mark.asyncio
async def test_different_visit_creates_condition(pipeline):
    client, hapi = pipeline
    await send(client, ADT, dict(load(ADT), visitNumber="VN00002"))
    assert hapi.count("Condition") == 2


@pytest.mark.asyncio
async def test_new_recorded_date_same_visit(pipeline):
    client, hapi = pipeline
    payload = load(ADT)
    payload["diagnoses"][0]["recordedDate"] = "20260528093000"
    await send(client, ADT, payload)
    assert hapi.count("Condition") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("has_date, expected", [(True, 1), (False, 2)])
async def test_diagnosis_without_visit(empty_pipeline, has_date, expected):
    client, hapi = empty_pipeline
    payload = load(ADT)
    del payload["visitNumber"]
    if not has_date:
        del payload["diagnoses"][0]["recordedDate"]
    for _ in range(2):
        await send(client, ADT, payload)
    assert hapi.count("Condition") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp", ["", "202604201130"])
async def test_missing_or_partial_message_time_allows_update(pipeline, timestamp):
    client, hapi = pipeline
    payload = correction()
    if timestamp:
        payload["messageDatetime"] = timestamp
    else:
        del payload["messageDatetime"]
    await send(client, ORU, payload)
    assert hapi.count("Observation") == 3
    assert weight(hapi)["valueQuantity"]["value"] == 69.5
    assert "issued" not in weight(hapi)


@pytest.mark.asyncio
async def test_failed_fresh_search_prevents_write(pipeline, monkeypatch, tmp_path):
    client, hapi = pipeline
    monkeypatch.setenv("DEADLETTER_DIR", str(tmp_path))
    original = json.dumps(hapi.resources["Observation"])

    def fail_search(request):
        if request.url.path == "/fhir/Observation":
            assert request.method == "GET"
            assert request.headers["Cache-Control"] == "no-cache"
            return httpx.Response(503)
        return hapi.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_search)) as failing:
        working = app.state.http_client
        app.state.http_client = failing
        try:
            response = await client.post(ORU[0], json=correction())
        finally:
            app.state.http_client = working
    assert response.status_code == 502
    assert list(tmp_path.glob("*.json"))
    assert json.dumps(hapi.resources["Observation"]) == original


@pytest.mark.asyncio
async def test_time_alone_identifies_results(empty_pipeline):
    client, hapi = empty_pipeline
    await send(client, ADT)
    await send(client, ORM)
    payload = load(ORU)
    del payload["orderNumber"]
    payload["observations"][0]["observationDatetime"] = ""
    for _ in range(2):
        await send(client, ORU, payload)
    assert hapi.count("Observation") == 3
    for result in payload["observations"]:
        result["observationDatetime"] = "20260420104500"
    await send(client, ORU, payload)
    assert hapi.count("Observation") == 6


@pytest.mark.asyncio
async def test_visit_number_cannot_collide_with_date(empty_pipeline):
    client, hapi = empty_pipeline
    payload = load(ADT)
    payload["visitNumber"] = payload["diagnoses"][0]["recordedDate"]
    await send(client, ADT, payload)
    del payload["visitNumber"]
    await send(client, ADT, payload)
    assert hapi.count("Condition") == 2
