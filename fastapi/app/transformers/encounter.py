import re

from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.coding import Coding
from fhir.resources.R4B.encounter import Encounter
from fhir.resources.R4B.identifier import Identifier
from fhir.resources.R4B.meta import Meta
from fhir.resources.R4B.narrative import Narrative
from fhir.resources.R4B.period import Period
from fhir.resources.R4B.reference import Reference

from app.models.adt_payload import AdtPayload
from app.models.orm_payload import OrmPayload
from app.profiles.base import ProfileConfig
from app.valuesets.hl7_to_fhir_encounter import map_encounter_status, map_patient_class

VISIT_NUMBER_SYSTEM = "http://hospital.local/visit-number"
PARTICIPATION_TYPE_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ParticipationType"
SNOMED_SYSTEM = "http://snomed.info/sct"
ANTENATAL_CARE_CODE = "424525001"
ANTENATAL_CARE_DISPLAY = "Antenatal care"


def _hl7_datetime_to_iso(hl7_dt: str, timezone_offset: str) -> str:
    """Convert HL7 datetime YYYYMMDDHHMMSS to ISO 8601 with configurable offset."""
    cleaned = re.sub(r"[^0-9]", "", hl7_dt)
    if len(cleaned) >= 14:
        return (
            f"{cleaned[:4]}-{cleaned[4:6]}-{cleaned[6:8]}"
            f"T{cleaned[8:10]}:{cleaned[10:12]}:{cleaned[12:14]}{timezone_offset}"
        )
    if len(cleaned) >= 8:
        return f"{cleaned[:4]}-{cleaned[4:6]}-{cleaned[6:8]}"
    return hl7_dt


def build_encounter(
    payload: OrmPayload | AdtPayload,
    patient_reference: str,
    profile: ProfileConfig,
) -> Encounter:
    period_kwargs = {}
    if payload.admitDatetime:
        period_kwargs["start"] = _hl7_datetime_to_iso(payload.admitDatetime, profile.timezone_offset)

    status = "in-progress"
    service_type = None
    if isinstance(payload, OrmPayload):
        status = map_encounter_status(payload.orderControl)
        if payload.dischargeDatetime:
            period_kwargs["end"] = _hl7_datetime_to_iso(payload.dischargeDatetime, profile.timezone_offset)
        service_type = CodeableConcept(
            coding=[
                Coding(
                    system=SNOMED_SYSTEM,
                    code=payload.serviceCode or ANTENATAL_CARE_CODE,
                    display=(payload.serviceDisplay or payload.serviceCode)
                    if payload.serviceCode
                    else ANTENATAL_CARE_DISPLAY,
                )
            ]
        )

    location = None
    if payload.location and payload.location.ward:
        ward = Reference(display=payload.location.ward)
        if payload.location.room:
            ward.identifier = Identifier(value=payload.location.room)
        location = [{"location": ward}]

    participant = None
    doctor = payload.attendingDoctor
    if doctor and (doctor.id or doctor.familyName or doctor.givenName):
        name = ", ".join(part for part in (doctor.familyName, doctor.givenName) if part)
        participant = [
            {
                "type": [
                    {
                        "coding": [
                            {
                                "system": PARTICIPATION_TYPE_SYSTEM,
                                "code": "ATND",
                                "display": "attender",
                            }
                        ]
                    }
                ],
                "individual": Reference(
                    identifier=Identifier(value=doctor.id) if doctor.id else None,
                    display=name or None,
                ),
            }
        ]

    encounter = Encounter(
        meta=Meta(profile=[profile.encounter_profile_url]),
        text=Narrative(
            status="generated",
            div=f'<div xmlns="http://www.w3.org/1999/xhtml">Encounter {payload.visitNumber}</div>',
        ),
        status=status,
        identifier=[Identifier(system=VISIT_NUMBER_SYSTEM, value=payload.visitNumber)],
        class_fhir=map_patient_class(payload.patientClass),
        serviceType=service_type,
        subject=Reference(reference=patient_reference),
        participant=participant,
        period=Period(**period_kwargs) if period_kwargs else None,
        location=location,
    )

    return encounter
