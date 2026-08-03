from pydantic import BaseModel


class ConsentPayload(BaseModel):
    correlationId: str  # noqa: N815
    mrn: str
    # Default basis is explicit patient consent (GDPR Art 6(1)(a)); callers pass
    # "gdpr-art-9-2-h" for the health-data-provision basis. See GDPR_POLICY_RULES in
    # transformers/consent.py for the supported codes.
    policyRule: str = "gdpr-art-6-1-a"  # noqa: N815
    provisionType: str = "permit"  # noqa: N815
    periodStart: str = ""  # noqa: N815
    periodEnd: str = ""  # noqa: N815
