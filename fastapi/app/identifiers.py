import json
import uuid

OBSERVATION_SYSTEM = "http://hospital.local/observation-key"
CONDITION_SYSTEM = "http://hospital.local/condition-key"


def identifier_value(parts: list[str]) -> str:
    """Keep field boundaries unambiguous and raw HL7 values out of search URLs."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(parts, separators=(",", ":"))))
