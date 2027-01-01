"""Check stored resource counts after replaying a single message."""

import json
from collections.abc import AsyncIterator
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from app.config import settings
from app.main import app
from app.transformers.ips_composition import build_ips_bundle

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
    assert hapi.count("Encounter") == 2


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


@pytest.mark.asyncio
async def test_replayed_admission_links_all_diagnoses(empty_pipeline):
    client, hapi = empty_pipeline
    payload = load(ADT)
    payload["diagnoses"].append({"code": "O48", "display": "Late pregnancy"})
    for _ in range(2):
        await send(client, ADT, payload)
    (visit,) = hapi.resources["Encounter"].values()
    assert visit["status"] == "in-progress"
    assert "serviceType" not in visit
    assert hapi.count("Condition") == 2
    for condition in hapi.resources["Condition"].values():
        assert condition["encounter"]["reference"] == f"Encounter/{visit['id']}"
        if condition["code"]["coding"][0]["code"] == "O80":
            assert (
                condition["identifier"][0]["value"]
                == "c4c5dd29-c7d3-5ca3-8f3f-9a3a6397c69b"
            )


@pytest.mark.asyncio
async def test_adt_preserves_existing_orm_visit(empty_pipeline):
    client, hapi = empty_pipeline
    await send(client, ADT, dict(load(ADT), visitNumber="", diagnoses=[]))
    await send(client, ORM)
    (visit,) = hapi.resources["Encounter"].values()
    original = json.dumps(visit)
    await send(client, ADT, dict(load(ADT), visitNumber=load(ORM)["visitNumber"]))
    (stored,) = hapi.resources["Encounter"].values()
    assert json.dumps(stored) == original
    (condition,) = hapi.resources["Condition"].values()
    assert condition["encounter"]["reference"] == f"Encounter/{visit['id']}"


@pytest.mark.asyncio
async def test_spaces_around_visit_number_keep_one_encounter(empty_pipeline):
    client, hapi = empty_pipeline
    visit = load(ORM)["visitNumber"]
    await send(client, ADT, dict(load(ADT), visitNumber=f" {visit} "))
    await send(client, ORM)
    assert hapi.count("Encounter") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("visit", ["", " "])
async def test_adt_without_visit(empty_pipeline, visit):
    client, hapi = empty_pipeline
    await send(client, ADT, dict(load(ADT), visitNumber=visit))
    assert hapi.count("Encounter") == 0
    (condition,) = hapi.resources["Condition"].values()
    assert "encounter" not in condition


@pytest.mark.asyncio
async def test_adt_without_diagnoses_validates_visit(empty_pipeline, monkeypatch):
    client, hapi = empty_pipeline
    monkeypatch.setattr(settings, "validate_before_persist", True)
    validated = []

    def validate(request):
        if request.url.path.endswith("/$validate"):
            resource = json.loads(request.content)
            assert hapi.count(resource["resourceType"]) == 0
            validated.append(resource["resourceType"])
            return httpx.Response(200, json={"issue": []})
        return hapi.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(validate)) as server:
        working = app.state.http_client
        app.state.http_client = server
        try:
            await send(client, ADT, dict(load(ADT), diagnoses=[]))
        finally:
            app.state.http_client = working
    assert validated == ["Patient", "Encounter"]
    assert hapi.count("Encounter") == 1
    assert hapi.count("Condition") == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("matches", [0, 1, 2])
async def test_bodyless_admission_response(
    empty_pipeline, monkeypatch, tmp_path, matches
):
    client, hapi = empty_pipeline
    monkeypatch.setenv("DEADLETTER_DIR", str(tmp_path))
    visit = "VN+1&2"
    system = "http://hospital.local/visit-number"
    for index in range(matches):
        key = str(12 + index)
        hapi.resources["Encounter"][key] = {
            "resourceType": "Encounter",
            "id": key,
            "identifier": [{"system": system, "value": visit}],
        }

    def bodyless(request):
        if request.url.path == "/fhir/Encounter":
            if request.method == "POST":
                assert hapi.count("Patient") == 1
                assert request.headers["If-None-Exist"] == (
                    "identifier=http%3A%2F%2Fhospital.local%2Fvisit-number%7CVN%2B1%262"
                )
                return httpx.Response(
                    200, headers={"Location": "/fhir/Encounter/12/_history/1"}
                )
            assert request.method == "GET"
            assert request.headers["Cache-Control"] == "no-cache"
            assert request.url.params["identifier"] == f"{system}|{visit}"
        return hapi.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(bodyless)) as server:
        working = app.state.http_client
        app.state.http_client = server
        try:
            response = await client.post(
                ADT[0], json=dict(load(ADT), visitNumber=visit)
            )
        finally:
            app.state.http_client = working
    if matches == 1:
        assert response.status_code == 200
        (condition,) = hapi.resources["Condition"].values()
        assert condition["encounter"]["reference"] == "Encounter/12"
    else:
        assert response.status_code == 502
        assert list(tmp_path.glob("*.json"))
        assert hapi.count("Condition") == 0


@pytest.mark.asyncio
async def test_ips_contains_admission_and_clinic(pipeline):
    _, hapi = pipeline
    (patient,) = hapi.resources["Patient"].values()
    bundle = build_ips_bundle(
        patient,
        list(hapi.resources["Condition"].values()),
        list(hapi.resources["Observation"].values()),
        list(hapi.resources["Encounter"].values()),
    )
    visits = [
        entry["resource"]
        for entry in bundle["entry"]
        if entry["resource"]["resourceType"] == "Encounter"
    ]
    assert {v["identifier"][0]["value"] for v in visits} == {"VN00001", "VN00012"}


def test_fake_hapi_conditional_post():
    hapi = FakeHapi()
    url = "http://test/fhir/Encounter"
    resource = {"identifier": [{"system": "urn:test", "value": "visit"}]}
    headers = {"If-None-Exist": "identifier=urn%3Atest%7Cvisit"}
    with httpx.Client(transport=httpx.MockTransport(hapi.handle)) as client:
        created = client.post(url, headers=headers, json=resource)
        assert created.status_code == 201
        existing = client.post(
            url, headers=headers, json=dict(resource, status="finished")
        )
        assert existing.status_code == 200
        assert existing.json() == created.json()
        assert client.post(url, json=resource).status_code == 201
        assert client.post(url, headers=headers, json=resource).status_code == 412
        assert hapi.count("Encounter") == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("newer_first", [True, False])
async def test_issued_order_across_offsets(empty_pipeline, newer_first):
    """SYNTHETIC — NOT REAL PATIENT DATA. Compare 09:00 UTC and 12:30 UTC."""
    client, hapi = empty_pipeline
    await send(client, ADT)
    await send(client, ORM)
    older = dict(load(ORU), messageDatetime="20260420110000+0200")
    newer = dict(correction(), messageDatetime="20260420090000-0330")
    first, second = (newer, older) if newer_first else (older, newer)
    await send(client, ORU, first)
    original_id = weight(hapi)["id"]
    await send(client, ORU, second)
    assert hapi.count("Observation") == 3
    assert weight(hapi)["id"] == original_id
    assert weight(hapi)["valueQuantity"]["value"] == 69.5


@pytest.mark.asyncio
class TestResourceValidation:
    """SYNTHETIC — NOT REAL PATIENT DATA."""

    @pytest.fixture(autouse=True)
    def deadletter_dir(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DEADLETTER_DIR", str(tmp_path))

    @staticmethod
    def assert_rejected(response, payload, tmp_path):
        assert response.status_code == 422
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["title"] == "Validation Error"
        assert response.json()["correlationId"] == payload["correlationId"]
        (path,) = tmp_path.iterdir()
        record = json.loads(path.read_text())
        assert record["payload"] == payload
        assert record["correlationId"] == payload["correlationId"]

    @pytest.mark.parametrize("bad_time", ["20260527253000", "20260527093000+1401"])
    @pytest.mark.parametrize("field", ["admitDatetime", "recordedDate"])
    async def test_corrected_adt(self, empty_pipeline, tmp_path, field, bad_time):
        client, hapi = empty_pipeline
        payload = load(ADT)
        target = payload if field == "admitDatetime" else payload["diagnoses"][0]
        target[field] = bad_time
        response = await client.post(ADT[0], json=payload)
        self.assert_rejected(response, payload, tmp_path)
        assert hapi.count("Patient") == 1
        assert hapi.count("Encounter") == (1 if field == "recordedDate" else 0)
        assert hapi.count("Condition") == 0

        await send(client, ADT)
        await send(client, ADT)
        assert hapi.count("Patient") == 1
        assert hapi.count("Encounter") == 1
        assert hapi.count("Condition") == 1

    @pytest.mark.parametrize("bad_time", ["20260420253000", "20260420103000+1401"])
    @pytest.mark.parametrize(
        "message,field",
        [
            (ORM, "admitDatetime"),
            (ORM, "dischargeDatetime"),
            (ORU, "observationDatetime"),
            (ORU, "messageDatetime"),
        ],
    )
    async def test_no_writes(
        self, empty_pipeline, tmp_path, caplog, message, field, bad_time
    ):
        client, hapi = empty_pipeline
        await send(client, ADT)
        before = deepcopy(hapi.resources)
        caplog.clear()
        payload = load(message)
        target = (
            payload["observations"][-1] if field == "observationDatetime" else payload
        )
        target[field] = bad_time
        response = await client.post(message[0], json=payload)
        self.assert_rejected(response, payload, tmp_path)
        assert hapi.resources == before
        assert bad_time not in response.text
        assert bad_time not in caplog.text

    async def test_private_birth_date(self, empty_pipeline, tmp_path, caplog):
        client, hapi = empty_pipeline
        payload = dict(load(ADT), birthDate="19920231")
        caplog.set_level("INFO")
        response = await client.post(ADT[0], json=payload)
        self.assert_rejected(response, payload, tmp_path)
        for value in ("19920231", "1992-02-31"):
            assert value not in response.text
            assert value not in caplog.text
        assert hapi.count("Patient") == 0

    async def test_invalid_hapi_json(self, empty_pipeline, tmp_path, monkeypatch):
        _, hapi = empty_pipeline

        async def invalid_json(*args, **kwargs):
            return httpx.Response(200, text="invalid JSON")

        monkeypatch.setattr(app.state.http_client, "get", invalid_json)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client:
            response = await client.post(ORM[0], json=load(ORM))
        assert response.status_code == 500
        assert not list(tmp_path.iterdir())
        assert hapi.count("Encounter") == 0

    async def test_unicode_identifier_before_bad_admission(self, empty_pipeline, tmp_path):
        client, hapi = empty_pipeline
        payload = dict(load(ADT), mrn="SYNTHÉTIQUE-42", admitDatetime="20270229000000")
        response = await client.post(ADT[0], json=payload)
        self.assert_rejected(response, payload, tmp_path)
        assert hapi.count("Patient") == 1
        payload["admitDatetime"] = "20270228000000"
        await send(client, ADT, payload)
        assert hapi.count("Patient") == 1
        assert hapi.count("Encounter") == 1

    async def test_empty_correlation_id_uses_request_id(self, empty_pipeline, tmp_path):
        client, _ = empty_pipeline
        payload = dict(load(ADT), correlationId="", birthDate="19891131")
        response = await client.post(ADT[0], json=payload)
        assert response.status_code == 422
        assert response.json()["correlationId"] == response.headers["X-Correlation-ID"]
        (path,) = tmp_path.iterdir()
        record = json.loads(path.read_text())
        assert record["correlationId"] == response.headers["X-Correlation-ID"]
        assert record["payload"] == payload

    @pytest.mark.parametrize("prefix", ["synthetic", "syn/id"])
    async def test_distinct_dead_letters(self, empty_pipeline, tmp_path, prefix, monkeypatch):
        client, _ = empty_pipeline
        monkeypatch.setattr("app.errors.datetime", FrozenTime)
        payloads = [
            dict(load(ADT), correlationId=f"{prefix}-{i}", birthDate="19891131")
            for i in range(2)
        ]
        for payload in payloads:
            response = await client.post(ADT[0], json=payload)
            assert response.status_code == 422
            assert response.json()["correlationId"] == payload["correlationId"]
        records = [json.loads(path.read_text()) for path in tmp_path.iterdir()]
        assert len(records) == 2
        assert {r["correlationId"]: r["payload"] for r in records} == {
            p["correlationId"]: p for p in payloads
        }


class FrozenTime:
    @staticmethod
    def now(tz):
        return datetime(2026, 5, 27, tzinfo=tz)
