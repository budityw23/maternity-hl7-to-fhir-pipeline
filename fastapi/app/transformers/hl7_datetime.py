import re


def _hl7_datetime_to_iso(hl7_dt: str, timezone_offset: str) -> str:
    """Keep sender offsets at second precision and preserve legacy date-only output."""
    offset = re.fullmatch(r"([0-9]{4,14})(?:\.[0-9]+)?([+-])([0-9]{2})([0-9]{2})", hl7_dt.strip())
    if offset:
        hl7_dt, sign, hours, minutes = offset.groups()
        # Pydantic rejects hours >= 24 on full datetimes, but dates lose the offset.
        if int(hours) >= 24:
            if len(hl7_dt) < 14:
                raise ValueError("Invalid HL7 offset hours")
        elif int(minutes) >= 60:
            # Pydantic would silently carry excess minutes into the hour.
            raise ValueError("Invalid HL7 offset minutes")
        elif int(hours + minutes) > 1400:
            raise ValueError("FHIR offsets cannot exceed 14:00")
        timezone_offset = f"{sign}{hours}:{minutes}"

    cleaned = re.sub(r"[^0-9]", "", hl7_dt)
    if len(cleaned) >= 14:
        return (
            f"{cleaned[:4]}-{cleaned[4:6]}-{cleaned[6:8]}"
            f"T{cleaned[8:10]}:{cleaned[10:12]}:{cleaned[12:14]}{timezone_offset}"
        )
    if len(cleaned) >= 8:
        return f"{cleaned[:4]}-{cleaned[4:6]}-{cleaned[6:8]}"
    return hl7_dt
