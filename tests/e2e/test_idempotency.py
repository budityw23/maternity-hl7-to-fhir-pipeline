"""Replay synthetic HL7 through Mirth and check patient-scoped HAPI records."""

from uuid import uuid4

import pytest

pytestmark = pytest.mark.e2e


def search(hapi, resource_type, expected, **params):
    response = hapi.get(
        f"/{resource_type}",
        params={**params, "_total": "accurate"},
        headers={"Cache-Control": "no-cache"},
    )
    response.raise_for_status()
    bundle = response.json()
    assert bundle["total"] == expected, resource_type
    resources = [entry["resource"] for entry in bundle.get("entry", [])]
    assert len(resources) == expected
    return resources


@pytest.mark.parametrize("region,conditions,observations", [("au", 1, 3), ("eu", 2, 4)])
def test_replay_through_mirth(
    region, conditions, observations, samples_dir, tmp_path, mllp, hapi
):
    folder = samples_dir if region == "au" else samples_dir / "eu"
    run = uuid4().hex[:16]
    mrn = f"MR-{run}"

    def send(filename):
        lines = []
        for line in (folder / filename).read_text(encoding="utf-8").splitlines():
            fields = line.split("|")
            if fields[0] == "PID":
                identifiers = fields[3].split("~")
                for index, identifier in enumerate(identifiers):
                    components = identifier.split("^")
                    if components[4] == "MR":
                        components[0] = mrn
                        identifiers[index] = "^".join(components)
                fields[3] = "~".join(identifiers)
            elif fields[0] == "PV1":
                fields[19] = ("A-" if filename.startswith("adt") else "V-") + run
            lines.append("|".join(fields))
        sample = tmp_path / filename
        sample.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ack = mllp(str(sample))
        assert "MSA|AA" in ack, (filename, ack)

    for filename in (
        "adt_a01_normal_delivery.hl7",
        "orm_o01_antenatal_28w.hl7",
        "oru_r01_vitals.hl7",
    ):
        send(filename)
        send(filename)

    (patient,) = search(
        hapi, "Patient", 1, identifier=f"http://hospital.local/mrn|{mrn}"
    )
    subject = f"Patient/{patient['id']}"
    encounters = search(hapi, "Encounter", 2, subject=subject)
    visits = {
        identifier["value"]: encounter["id"]
        for encounter in encounters
        for identifier in encounter["identifier"]
        if identifier["system"] == "http://hospital.local/visit-number"
    }
    assert set(visits) == {f"A-{run}", f"V-{run}"}
    admission_id = visits[f"A-{run}"]
    assert admission_id != visits[f"V-{run}"]
    for condition in search(hapi, "Condition", conditions, subject=subject):
        assert condition["encounter"]["reference"] == f"Encounter/{admission_id}"
    search(hapi, "Observation", observations, subject=subject)

    if region == "au":
        for filename in ("oru_r01_vitals_correction.hl7", "oru_r01_vitals.hl7"):
            send(filename)
            results = search(hapi, "Observation", 3, subject=subject)
            (weight,) = [
                r for r in results if r["code"]["coding"][0]["code"] == "29463-7"
            ]
            assert weight["valueQuantity"]["value"] == 69.5
            assert weight["status"] == "corrected"
        send("oru_r01_vitals_other_order.hl7")
        search(hapi, "Observation", 6, subject=subject)
