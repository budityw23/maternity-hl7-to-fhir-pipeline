# Maternity HL7-to-FHIR Pipeline

> End-to-end HL7 v2.5 -> FHIR R4 transformation pipeline for Australian maternity care, featuring Mirth Connect integration, AU Base profile metadata, and blood pressure panel merging.

[![CI](https://github.com/budityw23/maternity-hl7-to-fhir-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/budityw23/maternity-hl7-to-fhir-pipeline/actions/workflows/ci.yml)

> **SYNTHETIC DATA ONLY** - All patient data in this repository is synthetic and generated for demonstration purposes. Not for clinical use.

## Articles

Two write-ups walk through the thinking behind this project:

- **[Bridging Legacy Hospital Messages to Modern Healthcare APIs](https://dev.to/budiwidhiyanto/maternity-hl7-to-fhir-pipeline-bridging-legacy-hospital-messages-to-modern-healthcare-apis-m1o)** — the end-to-end architecture and design decisions: HL7 v2 → FHIR R4 mapping, AU Base profiles, blood-pressure panel merging, idempotency, error handling, and correlation IDs.
- **[Why I Put Mirth Connect in Front of FastAPI Instead of Parsing HL7 in Python](https://dev.to/budiwidhiyanto/why-i-put-mirth-connect-in-front-of-fastapi-instead-of-parsing-hl7-in-python-jh3)** — why the pipeline splits protocol handling (Mirth: MLLP, HL7 parsing, routing, ACK/NACK) from transformation (FastAPI: FHIR mapping, Pydantic validation), and the trade-offs of that boundary.

## Related Project

**[maternity-fhir-to-omop](https://github.com/budityw23/maternity-fhir-to-omop)** reads the FHIR resources that this pipeline stores and loads them into an OMOP CDM 5.4 research database.

## Architecture

```mermaid
graph LR
    subgraph "Hospital"
        HIS[Hospital<br/>Information<br/>System]
    end

    subgraph "Docker Compose - maternity-net"
        subgraph "Mirth Connect 4.5"
            MLLP[MLLP Listener<br/>:6661]
            PARSE[HL7 v2.5 Parser]
            ROUTE[Message Router]
        end

        subgraph "FastAPI :8000"
            ADT["/fhir/Patient<br/>ADT^A01"]
            ORM["/fhir/Encounter<br/>ORM^O01"]
            ORU["/fhir/Observation/bundle<br/>ORU^R01"]
            XFORM["Transformers<br/>(Patient, Condition,<br/>Encounter, Observation)"]
            VALID["fhir.resources<br/>Pydantic Validation"]
        end

        subgraph "HAPI FHIR v7.0.3 :8081"
            FHIR[FHIR R4 REST API]
            DB[(H2 Database)]
        end
    end

    HIS -->|HL7 v2.5<br/>MLLP| MLLP
    MLLP --> PARSE --> ROUTE
    ROUTE -->|flat JSON| ADT
    ROUTE -->|flat JSON| ORM
    ROUTE -->|flat JSON| ORU
    ADT --> XFORM
    ORM --> XFORM
    ORU --> XFORM
    XFORM --> VALID
    VALID -->|FHIR R4<br/>REST| FHIR
    FHIR --> DB

    style HIS fill:#e1f5fe
    style MLLP fill:#fff3e0
    style PARSE fill:#fff3e0
    style ROUTE fill:#fff3e0
    style ADT fill:#e8f5e9
    style ORM fill:#e8f5e9
    style ORU fill:#e8f5e9
    style XFORM fill:#e8f5e9
    style VALID fill:#e8f5e9
    style FHIR fill:#fce4ec
    style DB fill:#fce4ec
```

## Multi-Jurisdiction Support

The pipeline supports both Australian (AU Base) and European (EU Base/Core) FHIR profiles, controlled by environment variables:

```bash
# Australian mode (default)
docker compose up --build

# European mode (UK identifiers)
PROFILE_REGION=eu PROFILE_COUNTRY=uk docker compose up --build
```

### Supported Regions

| Region | `PROFILE_REGION` | Profile Basis | National ID |
|---|---|---|---|
| Australia | `au` (default) | AU Base 4.x | IHI |
| UK | `eu` + `PROFILE_COUNTRY=uk` | HL7 EU Base/Core | NHS Number |
| Netherlands | `eu` + `PROFILE_COUNTRY=nl` | HL7 EU Base/Core | BSN |
| Germany | `eu` + `PROFILE_COUNTRY=de` | HL7 EU Base/Core | KVNR |
| Ireland | `eu` + `PROFILE_COUNTRY=ie` | HL7 EU Base/Core | PPS Number |

### Additional EU Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/fhir/IPS` | Generate International Patient Summary Bundle |
| POST | `/fhir/Consent` | Create GDPR Consent resource (EU only) |

See `AU-CONTEXT.md` and `EU-CONTEXT.md` for jurisdiction-specific healthcare standards details.

## Data Flow

```text
Hospital HIS -> MLLP (port 6661) -> Mirth Connect -> HTTP POST -> FastAPI -> HAPI FHIR Server
                                      (parse HL7)     (transform)    (persist FHIR R4)
```

1. Hospital system sends HL7 v2.5 messages via MLLP to Mirth Connect.
2. Mirth parses HL7 segments, extracts fields, and routes flat JSON by message type.
3. FastAPI receives JSON, builds FHIR R4 resources using `fhir.resources`, and validates with Pydantic.
4. Validated resources are persisted to HAPI FHIR Server through its REST API.
5. A correlation ID tracks each message end-to-end through structured JSON logs.

## Message Types

| HL7 Message | Trigger | FHIR Resources | Key Segments |
|---|---|---|---|
| `ADT^A01` | Patient admission | Patient + admission Encounter (with visit number) + Condition(s) | PID, PV1, EVN, DG1 |
| `ORM^O01` | Order placement | Encounter | PV1, ORC, OBR |
| `ORU^R01` | Observation result | Observation(s) | OBX, OBR |

### Blood Pressure Panel Merging

Consecutive OBX segments with LOINC codes `8480-6` (systolic) and `8462-4` (diastolic) are automatically merged into a single FHIR Observation with:

- Panel code `85354-9` (Blood pressure panel)
- Two `component[]` entries (systolic + diastolic)
- AU Base blood pressure profile metadata (`au-vitalsigns-bloodpressure`)
- Status set to the most conservative of the two readings
- Interpretation set from the worst-case non-normal flag

## Australian Healthcare Standards

| Standard | Detail |
|---|---|
| HL7 v2 | 2.5 |
| FHIR | R4 (4.0.1) |
| AU Base | 4.x profile URLs on Patient, Condition, Encounter, BP Observation |
| IHI | `http://ns.electronichealth.net.au/id/hi/ihi/1.0` |
| MRN | `http://hospital.local/mrn` |
| ICD-10-AM | `http://hl7.org.au/fhir/CodeSystem/icd-10-am` |
| SNOMED CT | `http://snomed.info/sct` (AU edition) |
| LOINC | `http://loinc.org` |
| UCUM | `http://unitsofmeasure.org` |

## Quick Start

### Prerequisites

- Docker and Docker Compose v2
- Python 3.11+ for local development and the MLLP test client

### Run

```bash
./scripts/up.sh
```

This starts all three services, waits for health checks, and deploys the Mirth channel
in one step. The MLLP listener on port 6661 will be live when the script completes.

For EU mode:

```bash
PROFILE_REGION=eu PROFILE_COUNTRY=uk ./scripts/up.sh
```

For manual control, you can still run the steps separately:

```bash
docker compose up -d --build
./scripts/import_channels.sh          # deploy Mirth channel
```

Services will be available at:

- **FastAPI**: http://localhost:8000
- **HAPI FHIR**: http://localhost:8081/fhir
- **Mirth Connect Admin**: https://localhost:8443
- **MLLP Listener**: port `6661`

> **Note:** `./scripts/up.sh` handles channel deployment automatically. For manual
> deployment or Admin-UI import, see [mirth/README.md](mirth/README.md).

### Health Check

```bash
curl http://localhost:8000/health
```

Expected response:

```json
{"status": "ok", "hapi": "up", "version": "0.1.0"}
```

## Usage Examples

### 1. Admit a Patient (`ADT^A01`)

Send via MLLP:

```bash
python scripts/mllp_send.py samples/adt_a01_normal_delivery.hl7
```

Or directly to FastAPI:

```bash
curl -s -X POST http://localhost:8000/fhir/Patient \
  -H "Content-Type: application/json" \
  -H "X-Correlation-ID: demo-001" \
  -d '{
    "correlationId": "demo-001",
    "messageType": "ADT^A01",
    "mrn": "1234567",
    "ihi": "8003608166690503",
    "name": {"family": "TEST", "given": "PATIENT", "middle": "MARY", "prefix": "MS"},
    "birthDate": "19920315",
    "gender": "F",
    "address": {"line": "14 SAMPLE ST", "city": "SYDNEY", "state": "NSW", "postalCode": "2000", "country": "AU"},
    "phone": "0412345678",
    "diagnoses": [{"code": "O80", "display": "Encounter for full-term uncomplicated delivery", "recordedDate": "20260527093000"}]
  }'
```

Example response:

```json
{"patientId": "1", "conditionIds": ["2"], "correlationId": "demo-001"}
```

### 2. Place an Order (`ORM^O01`)

```bash
python scripts/mllp_send.py samples/orm_o01_antenatal_28w.hl7
```

Or directly:

```bash
curl -s -X POST http://localhost:8000/fhir/Encounter \
  -H "Content-Type: application/json" \
  -H "X-Correlation-ID: demo-002" \
  -d '{
    "correlationId": "demo-002",
    "messageType": "ORM^O01",
    "mrn": "1234567",
    "visitNumber": "VN00001",
    "patientClass": "I",
    "admitDatetime": "20260527093000",
    "location": {"ward": "MAT_WARD", "room": "301", "facility": "RPA"},
    "attendingDoctor": {"id": "DR_SMITH", "familyName": "SMITH", "givenName": "SARAH"},
    "orderControl": "NW",
    "serviceCode": "424525001",
    "serviceDisplay": "Antenatal care"
  }'
```

### 3. Send Observations (`ORU^R01`)

```bash
python scripts/mllp_send.py samples/oru_r01_vitals.hl7
```

Or directly with a blood pressure panel:

```bash
curl -s -X POST http://localhost:8000/fhir/Observation/bundle \
  -H "Content-Type: application/json" \
  -H "X-Correlation-ID: demo-003" \
  -d '{
    "correlationId": "demo-003",
    "messageType": "ORU^R01",
    "mrn": "1234567",
    "visitNumber": "VN00001",
    "observations": [
      {"setId": 1, "code": "8480-6", "display": "Systolic BP", "value": 118, "unitCode": "mm[Hg]", "unitDisplay": "mmHg", "status": "F"},
      {"setId": 2, "code": "8462-4", "display": "Diastolic BP", "value": 76, "unitCode": "mm[Hg]", "unitDisplay": "mmHg", "status": "F"},
      {"setId": 3, "code": "29463-7", "display": "Body weight", "value": 68.5, "unitCode": "kg", "unitDisplay": "kg", "status": "F"},
      {"setId": 4, "code": "11616-0", "display": "Fetal Heart Rate", "value": 145, "unitCode": "/min", "unitDisplay": "beats/min", "status": "F"}
    ]
  }'
```

### 4. Verify in HAPI FHIR

```bash
# All patients
curl -s http://localhost:8081/fhir/Patient | python -m json.tool

# Patient by MRN
curl -s "http://localhost:8081/fhir/Patient?identifier=http://hospital.local/mrn|1234567"

# All observations for a patient
curl -s "http://localhost:8081/fhir/Observation?patient=1"

# Blood pressure observations only
curl -s "http://localhost:8081/fhir/Observation?code=85354-9"
```

## API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Health check (FastAPI + HAPI status) |
| `POST` | `/fhir/Patient` | ADT flat JSON -> Patient + optional admission Encounter + Condition(s) |
| `POST` | `/fhir/Encounter` | ORM flat JSON -> Encounter |
| `POST` | `/fhir/Observation/bundle` | ORU observations -> Observation(s) with BP merge |
| `POST` | `/fhir/IPS` | Generate International Patient Summary Bundle |
| `POST` | `/fhir/Consent` | Create GDPR Consent resource (EU only) |
| `POST` | `/fhir/validate/{resource_type}` | Validate a FHIR resource via HAPI `$validate` |

## Error Handling

The Patient, Encounter and Observation ingestion endpoints return RFC 7807 `application/problem+json` errors.

- **Request model validation failures** and **invalid message values detected while building a Patient, Encounter, Condition or Observation** return `422 Validation Error` and write a dead-letter file. For resource construction failures, the file contains the original JSON payload and correlation ID. The response identifies the resource type without exposing the invalid value.
- **Missing patients on ORM or ORU requests** and **profile checks reporting error or fatal issues** return `422` without a dead-letter file.
- **HAPI HTTP errors handled as gateway failures** return `502` and write a dead-letter file.
- **Unexpected server errors**, including malformed JSON in a successful patient lookup response, return `500` without a dead-letter file.

Dead-letter files default to `./deadletter/` (override with `DEADLETTER_DIR`). Filenames include a UTC timestamp and a unique suffix. Up to eight characters of the correlation ID appear in the filename, with unsafe characters replaced by underscores. If the submitted ID is blank, resource construction errors use the request correlation ID.

INFO logs contain identifiers and correlation IDs, not names or dates of birth.

ADT saves the Patient before building the Encounter and Conditions. A later validation failure leaves earlier saves in place. Resend the corrected message with the same MRN and visit number to reuse those records.

## Testing

```bash
# Install dev dependencies
cd fastapi && pip install ".[dev]"

# Run all tests with coverage
cd .. && python -m pytest tests/ -v --cov=fastapi/app --cov-report=term-missing --cov-fail-under=80

# Unit tests only
python -m pytest tests/unit/ -v

# Integration tests only
python -m pytest tests/integration/ -v

# Lint
cd fastapi && ruff check app/

# Type check
cd fastapi && mypy app/ --ignore-missing-imports
```

### E2E Tests (requires Docker stack)

End-to-end tests exercise the full MLLP -> Mirth -> FastAPI -> HAPI FHIR flow:

```bash
# Start the stack first
./scripts/up.sh

# Run AU E2E tests
python -m pytest tests/e2e/ -v

# Run EU E2E tests (requires EU-mode stack)
./scripts/reset.sh
PROFILE_REGION=eu PROFILE_COUNTRY=uk ./scripts/up.sh
python -m pytest tests/e2e/test_eu_pipeline.py -v
```

FHIR data is kept in the `hapi-data` volume and survives restarts. `reset.sh` deletes it.

E2E tests auto-skip when the Docker stack is not running, so `pytest tests/` remains safe to run without Docker.

**Test suite** · 379 tests. The 356 unit and integration tests cover 95.04% of application lines. The other 23 tests require the live Docker stack.

## Project Structure

```text
maternity-hl7-to-fhir/
|-- docker-compose.yml              # 3-service orchestration
|-- fastapi/
|   |-- Dockerfile
|   |-- pyproject.toml
|   `-- app/
|       |-- main.py                 # FastAPI routes + lifespan
|       |-- config.py               # pydantic-settings (env vars)
|       |-- errors.py               # RFC 7807 problem+json
|       |-- logging_setup.py        # Structured JSON logging
|       |-- middleware.py           # X-Correlation-ID middleware
|       |-- models/                 # Pydantic payload models
|       |   |-- adt_payload.py      # ADT^A01 input
|       |   |-- orm_payload.py      # ORM^O01 input
|       |   `-- oru_payload.py      # ORU^R01 input
|       |-- transformers/           # HL7 -> FHIR mapping
|       |   |-- patient.py          # Patient resource
|       |   |-- condition.py        # Condition resource
|       |   |-- encounter.py        # Encounter resource
|       |   `-- observation.py      # Observation + BP panel
|       |-- clients/                # HAPI FHIR client helpers
|       |   |-- hapi_client.py      # Upsert/create + profile seeding
|       |   |-- patient_resolver.py # MRN -> Patient ID lookup
|       |   `-- encounter_resolver.py # Visit number -> Encounter ID lookup
|       `-- valuesets/              # Terminology mappings
|           |-- hl7_to_fhir_gender.py
|           |-- hl7_to_fhir_encounter.py
|           `-- hl7_to_fhir_observation.py
|-- hapi/
|   |-- Dockerfile                  # HAPI FHIR v7.0.3 wrapper
|   |-- application.yaml
|   `-- HealthCheck.java
|-- mirth/
|   |-- channels/                   # Mirth channel XML configs
|   `-- code_templates/
|-- samples/                        # Synthetic HL7 messages
|   |-- adt_a01_normal_delivery.hl7
|   |-- orm_o01_antenatal_28w.hl7
|   |-- oru_r01_vitals.hl7
|   `-- invalid/
|       `-- adt_missing_mrn.hl7
|-- scripts/
|   |-- mllp_send.py                # MLLP test client
|   |-- reset.sh                    # Full reset
|   `-- demo.sh                     # Walkthrough demo
|-- tests/
|   |-- unit/                       # 234 unit tests
|   `-- integration/                # 59 integration tests
|-- deadletter/                     # Failed message store (gitignored)
|-- logs/                           # Runtime logs (gitignored)
`-- .github/workflows/ci.yml        # CI: lint + type check + test
```

## Tech Stack

- **Python 3.11+**, FastAPI, Pydantic v2, `fhir.resources`
- **Mirth Connect 4.5** for MLLP listening and HL7 v2.5 parsing
- **HAPI FHIR Server v7.0.3** for FHIR R4 persistence
- **Docker Compose** for local orchestration
- **pytest** and **respx** for unit and Docker-free integration tests
- **ruff** for linting and **mypy --strict** for type checking
- **httpx** for async HTTP client calls

## Key Design Decisions

| Decision | Rationale |
|---|---|
| Idempotent writes | ADT uses conditional POST to preserve an existing Encounter and links each Condition to that visit. Without a visit number, ADT omits the Encounter and link. Patient, ORM Encounter, Observation and Condition use conditional PUT when a stable identifier is available. For a matching Observation, an older message is ignored when both issue times are known. |
| Explicit FHIR model construction | Resources pass `fhir.resources` Pydantic validation before HAPI submission |
| BP panel merging | Consecutive systolic/diastolic OBX values become a single BP Observation |
| RFC 7807 error responses | Standard `problem+json` bodies make failures predictable for upstream systems |
| Dead-letter queue | Failed payloads are preserved for debugging and replay |
| Correlation ID propagation | `X-Correlation-ID` is emitted in responses and every structured log line |
| No PHI in INFO logs | Operational logs identify messages without logging names or dates of birth |
| AU profile metadata | Patient, Condition, Encounter, and BP Observation include AU profile URLs |
| HL7 timestamp offsets | ISO 8601 datetimes preserve the sender’s local time and UTC offset when supplied as `±HHMM`. Timestamps with a full date but no seconds produce a date only. |

### Known limitations

- Timestamps without an offset use a fixed regional offset (`+10:00` for AU and `+01:00` for EU). Daylight saving time is not applied.
- Resending a result with neither an order number nor an observation time creates a new record. The same applies to a diagnosis with neither a visit number nor a recorded date.
- A correction that changes the observation time creates a new result.
- Observations and Conditions saved before this change lack the new identifiers. The first resend creates another copy.
- When a message contains two blood pressure readings, only the last pair is kept.
- A correction that contains only the systolic or only the diastolic value creates a separate result. The original blood pressure panel is not updated.

## FHIR Validation

Resources are validated at two levels:

1. **Client-side** (always on): `fhir.resources` Pydantic models validate structure before HAPI submission.
2. **Server-side** (opt-in): HAPI `$validate` checks profile conformance against loaded StructureDefinitions.

### Enable Pre-Persist Validation

```bash
# In docker-compose.yml or .env
VALIDATE_BEFORE_PERSIST=true
```

When enabled, each resource is validated via `$validate` before persisting. Validation errors return `422` with diagnostic messages.

### Validate a Resource Manually

```bash
curl -s -X POST http://localhost:8000/fhir/validate/Patient \
  -H "Content-Type: application/json" \
  -d '{"resourceType": "Patient", "name": [{"family": "Test"}]}' | python -m json.tool
```

### AU Base Profiles Applied

| Resource | Profile URL |
|---|---|
| Patient | `http://hl7.org.au/fhir/StructureDefinition/au-patient` |
| Condition | `http://hl7.org.au/fhir/StructureDefinition/au-condition` |
| Encounter | `http://hl7.org.au/fhir/StructureDefinition/au-encounter` |
| Observation (BP) | `http://hl7.org.au/fhir/StructureDefinition/au-vitalsigns-bloodpressure` |

> **Note**: The demo seeds minimal placeholder StructureDefinitions. For full profile validation, load the [AU Base IG package](https://build.fhir.org/ig/hl7au/au-fhir-base/) into HAPI.

## Demo

### Run the Interactive Demo

```bash
# Ensure services are running
docker compose up -d

# Run the demo script
./scripts/demo.sh
```

### Record a Demo GIF

```bash
# Install asciinema
pip install asciinema

# Record
asciinema rec demo.cast -c "./scripts/demo.sh"

# Convert to GIF (requires agg: https://github.com/asciinema/agg)
agg demo.cast demo.gif
```

## License

MIT. See [LICENSE](LICENSE).
