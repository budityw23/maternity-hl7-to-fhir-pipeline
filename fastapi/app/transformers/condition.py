from fhir.resources.codeableconcept import CodeableConcept
from fhir.resources.coding import Coding
from fhir.resources.condition import Condition
from fhir.resources.identifier import Identifier
from fhir.resources.meta import Meta
from fhir.resources.narrative import Narrative
from fhir.resources.reference import Reference

from app.identifiers import CONDITION_SYSTEM, identifier_value
from app.models.adt_payload import AdtPayload, DiagnosisPayload
from app.profiles.base import ProfileConfig
from app.transformers.hl7_datetime import _hl7_datetime_to_iso

CLINICAL_STATUS_SYSTEM = "http://terminology.hl7.org/CodeSystem/condition-clinical"
VERIFICATION_STATUS_SYSTEM = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
CATEGORY_SYSTEM = "http://terminology.hl7.org/CodeSystem/condition-category"


def build_condition(
    diagnosis: DiagnosisPayload,
    patient_reference: str,
    profile: ProfileConfig,
) -> Condition:
    """Build a single FHIR Condition from a DiagnosisPayload."""
    condition = Condition(
        meta=Meta(profile=[profile.condition_profile_url]),
        text=Narrative(
            status="generated",
            div=f'<div xmlns="http://www.w3.org/1999/xhtml">Condition {diagnosis.code}</div>',
        ),
        clinicalStatus=CodeableConcept(coding=[Coding(system=CLINICAL_STATUS_SYSTEM, code="active")]),
        verificationStatus=CodeableConcept(coding=[Coding(system=VERIFICATION_STATUS_SYSTEM, code="confirmed")]),
        category=[CodeableConcept(coding=[Coding(system=CATEGORY_SYSTEM, code="encounter-diagnosis")])],
        code=CodeableConcept(
            coding=[
                Coding(
                    system=profile.diagnosis_code_system,
                    code=diagnosis.code,
                    display=diagnosis.display,
                )
            ]
        ),
        subject=Reference(reference=patient_reference),
    )

    if diagnosis.recordedDate:
        condition.recordedDate = _hl7_datetime_to_iso(
            diagnosis.recordedDate, profile.timezone_offset
        )

    return condition


def build_conditions(
    payload: AdtPayload,
    patient_reference: str,
    profile: ProfileConfig,
    encounter_reference: str | None = None,
) -> list[Condition]:
    """Build Condition resources for all diagnoses in an ADT payload."""
    conditions = []
    for dx in payload.diagnoses:
        condition = build_condition(dx, patient_reference, profile)
        if encounter_reference:
            condition.encounter = Reference(reference=encounter_reference)
        if payload.visitNumber or dx.recordedDate:
            source = "visit" if payload.visitNumber else "date"
            parts = [payload.mrn, dx.code, source, payload.visitNumber or dx.recordedDate]
            condition.identifier = [Identifier(system=CONDITION_SYSTEM, value=identifier_value(parts))]
        conditions.append(condition)
    return conditions
