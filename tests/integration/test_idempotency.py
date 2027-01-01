"""Check stored resource counts after replaying a single message."""

import json
from collections.abc import AsyncIterator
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


async def send(client: httpx.AsyncClient, message: tuple[str, str]) -> None:
    path, filename = message
    payload = json.loads((FIXTURES / filename).read_text(encoding="utf-8"))
    response = await client.post(path, json=payload)
    assert response.status_code == 200, response.text


@pytest_asyncio.fixture
async def pipeline() -> AsyncIterator[tuple[httpx.AsyncClient, FakeHapi]]:
    hapi = FakeHapi()
    async with app.router.lifespan_context(app):
        await app.state.http_client.aclose()
        app.state.http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(hapi.handle)
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            for message in (ADT, ORM, ORU):
                await send(client, message)
            yield client, hapi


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
