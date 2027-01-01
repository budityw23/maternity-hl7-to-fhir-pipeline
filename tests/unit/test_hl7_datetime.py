"""HL7 timestamp regressions. SYNTHETIC — NOT REAL PATIENT DATA."""

from pathlib import Path

import pytest
from app.identifiers import identifier_value
from app.models.adt_payload import AdtPayload
from app.models.orm_payload import OrmPayload
from app.models.oru_payload import OruPayload
from app.profiles.au_profile import AU_PROFILE
from app.profiles.eu_profile import build_eu_profile
from app.transformers.condition import _hl7_datetime_to_iso, build_conditions
from app.transformers.encounter import build_encounter
from app.transformers.observation import build_observations
from pydantic.v1 import ValidationError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PATIENT = "Patient/synthetic"


@pytest.mark.parametrize("profile", [AU_PROFILE, build_eu_profile()], ids=["au", "eu"])
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("20260527093000+0000", "2026-05-27T09:30:00+00:00"),
        ("20260527093000-0330", "2026-05-27T09:30:00-03:30"),
        ("20260527093000.1234+0545", "2026-05-27T09:30:00+05:45"),
        ("202605270930+0000", "2026-05-27"),
        ("202605270930.1234-0330", "2026-05-27"),
        ("20260527+1000", "2026-05-27"),
        (" 20260527093000+0000", "2026-05-27T09:30:00+00:00"),
        ("20260527093000-0330 ", "2026-05-27T09:30:00-03:30"),
        ("20260527093000", "2026-05-27T09:30:00{zone}"),
        ("20260527093000.12", "2026-05-27T09:30:00{zone}"),
        ("202605270930", "2026-05-27"),
        ("20260527", "2026-05-27"),
        ("202605", "202605"),
        ("", ""),
        ("2026-05-27", "2026-05-27"),
        ("2026-05-27 09:30:00", "2026-05-27T09:30:00{zone}"),
    ],
)
def test_hl7_datetime(profile, raw, expected):
    zone = profile.timezone_offset
    assert _hl7_datetime_to_iso(raw, zone) == expected.format(zone=zone)


def test_encounter_period_preserves_both_offsets():
    payload = OrmPayload.model_validate_json((FIXTURES / "orm_o01_payload.json").read_text())
    payload.admitDatetime = "20260527093000+0545"
    payload.dischargeDatetime = "20260527113000-0330"
    period = build_encounter(payload, PATIENT, AU_PROFILE).period
    assert period.start.isoformat() == "2026-05-27T09:30:00+05:45"
    assert period.end.isoformat() == "2026-05-27T11:30:00-03:30"


@pytest.mark.parametrize("raw", ["20260527253000", "20260527093000+9999"])
def test_invalid_encounter_timestamp_fails_fhir_validation(raw):
    payload = OrmPayload.model_validate_json((FIXTURES / "orm_o01_payload.json").read_text())
    payload.admitDatetime = raw
    with pytest.raises(ValidationError, match="invalid datetime format"):
        build_encounter(payload, PATIENT, AU_PROFILE)


def test_condition_uses_raw_date_for_identifier():
    payload = AdtPayload.model_validate_json((FIXTURES / "adt_a01_payload.json").read_text())
    payload.visitNumber = ""
    raw = "20260527093000.12-0330"
    payload.diagnoses[0].recordedDate = raw
    condition, = build_conditions(payload, PATIENT, AU_PROFILE)
    assert condition.identifier[0].value == identifier_value([payload.mrn, "O80", "date", raw])
    assert condition.recordedDate.isoformat() == "2026-05-27T09:30:00-03:30"


def test_single_and_panel_preserve_offsets_and_raw_identifiers():
    payload = OruPayload.model_validate_json((FIXTURES / "oru_r01_payload.json").read_text())
    raw = "20260527093000.1234+0545"
    for item in payload.observations:
        item.observationDatetime = raw
    payload.messageDatetime = "20260527103000-0330"
    results = build_observations(payload, PATIENT, None, AU_PROFILE)
    by_code = {obs.code.coding[0].code: obs for obs in results}
    for code in ("29463-7", "85354-9"):
        obs = by_code[code]
        parts = [payload.mrn, payload.visitNumber, payload.orderNumber, code, "", raw]
        assert obs.identifier[0].value == identifier_value(parts)
        assert obs.effectiveDateTime.isoformat() == "2026-05-27T09:30:00+05:45"
        assert obs.issued.isoformat() == "2026-05-27T10:30:00-03:30"


def test_invalid_offset_minutes_are_not_normalized():
    payload = OrmPayload.model_validate_json((FIXTURES / "orm_o01_payload.json").read_text())
    payload.admitDatetime = "20260527093000+1260"
    with pytest.raises(ValueError):
        build_encounter(payload, PATIENT, AU_PROFILE)


def test_invalid_offset_cannot_be_discarded_with_short_time():
    with pytest.raises(ValueError):
        _hl7_datetime_to_iso("202605270930+9999", AU_PROFILE.timezone_offset)


@pytest.mark.parametrize("sign", ["+", "-"])
def test_fhir_offset_limit(sign):
    raw = "20260527093000" + sign
    zone = AU_PROFILE.timezone_offset
    assert _hl7_datetime_to_iso(raw + "1400", zone) == f"2026-05-27T09:30:00{sign}14:00"
    with pytest.raises(ValueError):
        _hl7_datetime_to_iso(raw + "1401", zone)
    with pytest.raises(ValueError):
        _hl7_datetime_to_iso(raw + "1500", zone)
