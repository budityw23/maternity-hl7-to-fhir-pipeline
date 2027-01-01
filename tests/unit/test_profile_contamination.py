"""Cross-contamination tests.

The SAME HL7-derived payload, run through the AU and EU profiles, must never leak one
region's profile URLs / identifier systems / terminology into the other region's FHIR
output. This backs the EU article's testing claim ("AU values never appear in EU output
and vice versa"). Transformer *logic* is region-agnostic; only the ProfileConfig differs.
"""

import json

import pytest
from app.models.adt_payload import (
    AddressPayload,
    AdtPayload,
    DiagnosisPayload,
    NamePayload,
)
from app.models.oru_payload import ObservationPayload, OruPayload
from app.profiles.au_profile import AU_PROFILE
from app.profiles.eu_profile import build_eu_profile
from app.transformers.condition import build_conditions
from app.transformers.observation import build_observations
from app.transformers.patient import build_patient


def _json(resource: object) -> str:
    if hasattr(resource, "model_dump"):
        return json.dumps(resource.model_dump(mode="json", exclude_none=True))
    return resource.json(by_alias=True, exclude_none=True)  # type: ignore[attr-defined]


def _adt() -> AdtPayload:
    return AdtPayload(
        correlationId="x",
        mrn="1234567",
        ihi="8003608166690503",
        name=NamePayload(family="TEST", given="PATIENT", middle="MARY"),
        birthDate="19920315",
        gender="F",
        address=AddressPayload(
            line="14 SAMPLE ST", city="SYDNEY", state="NSW", postalCode="2000", country="AU"
        ),
        diagnoses=[DiagnosisPayload(code="O80", display="Delivery")],
    )


def _oru() -> OruPayload:
    return OruPayload(
        correlationId="x",
        mrn="1234567",
        visitNumber="VN1",
        observations=[
            ObservationPayload(setId=1, code="8480-6", display="Systolic", value=118, unitCode="mm[Hg]"),
            ObservationPayload(setId=2, code="8462-4", display="Diastolic", value=76, unitCode="mm[Hg]"),
        ],
    )


def _all_output(profile: object) -> str:
    adt, oru = _adt(), _oru()
    parts = [_json(build_patient(adt, profile))]
    parts += [_json(c) for c in build_conditions(adt, "Patient/1", profile)]
    parts += [_json(o) for o in build_observations(oru, "Patient/1", None, profile)]
    return " ".join(parts)


AU_MARKERS = [
    "au-patient",
    "au-condition",
    "au-vitalsigns-bloodpressure",
    "hl7.org.au/fhir/CodeSystem/icd-10-am",
    "ns.electronichealth.net.au",
]
EU_MARKERS = [
    "patient-eu",
    "condition-eu-core",
    "fhir/sid/icd-10",
    "fhir.nhs.uk/Id/nhs-number",
]


def test_au_output_contains_only_au_values() -> None:
    out = _all_output(AU_PROFILE)
    for marker in AU_MARKERS:
        assert marker in out, f"expected AU marker missing: {marker}"
    for marker in EU_MARKERS:
        assert marker not in out, f"AU output leaked EU marker: {marker}"


def test_eu_output_contains_only_eu_values() -> None:
    out = _all_output(build_eu_profile("uk"))
    for marker in EU_MARKERS:
        assert marker in out, f"expected EU marker missing: {marker}"
    for marker in ["hl7.org.au", "icd-10-am", "ns.electronichealth.net.au"]:
        assert marker not in out, f"EU output leaked AU marker: {marker}"


@pytest.mark.parametrize(
    ("country", "system"),
    [
        ("uk", "https://fhir.nhs.uk/Id/nhs-number"),
        ("nl", "http://fhir.nl/fhir/NamingSystem/bsn"),
        ("de", "http://fhir.de/sid/gkv/kvid-10"),
        ("ie", "https://fhir.ie/sid/ppsn"),
    ],
)
def test_eu_national_id_by_country(country: str, system: str) -> None:
    assert system in _all_output(build_eu_profile(country))
