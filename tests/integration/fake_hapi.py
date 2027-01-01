"""In-memory HAPI subset for replay tests."""

import json
import re
from collections import defaultdict
from uuid import uuid4

import httpx


class FakeHapi:
    def __init__(self) -> None:
        self.resources: dict[str, dict[str, dict]] = defaultdict(dict)

    def count(self, resource_type: str) -> int:
        return len(self.resources[resource_type])

    def _save(
        self, request: httpx.Request, resource_type: str, resource_id: str
    ) -> httpx.Response:
        records = self.resources[resource_type]
        status = 200 if resource_id in records else 201
        resource = json.loads(request.content)
        resource["id"] = resource_id
        records[resource_id] = resource
        return httpx.Response(status, json=resource)

    def handle(self, request: httpx.Request) -> httpx.Response:
        method, url = request.method, request.url
        definition = re.fullmatch(r"/fhir/StructureDefinition/([^/]+)", url.path)
        if method == "PUT" and definition and not url.query:
            return self._save(request, "StructureDefinition", definition[1])

        endpoint = re.fullmatch(r"/fhir/([A-Z][a-zA-Z0-9]*)", url.path)
        unexpected = f"Unexpected request: {method} {url}"
        if not endpoint:
            raise AssertionError(unexpected)
        resource_type = endpoint[1]
        if method == "POST" and not url.query:
            if "If-None-Exist" not in request.headers:
                return self._save(request, resource_type, str(uuid4()))
            params = httpx.QueryParams(request.headers["If-None-Exist"]).multi_items()
        elif method in {"GET", "PUT"}:
            params = url.params.multi_items()
        else:
            raise AssertionError(unexpected)
        if len(params) != 1 or params[0][0] != "identifier":
            raise AssertionError(unexpected)
        system, _, value = params[0][1].partition("|")
        if not system or not value:
            raise AssertionError(unexpected)

        matches = [
            resource
            for resource in self.resources[resource_type].values()
            if any(
                identifier.get("system") == system and identifier.get("value") == value
                for identifier in resource.get("identifier", [])
            )
        ]
        if method == "GET":
            return httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "total": len(matches),
                    "entry": [{"resource": resource} for resource in matches],
                },
            )
        if len(matches) > 1:
            return httpx.Response(412)
        if method == "POST" and matches:
            return httpx.Response(200, json=matches[0])
        resource_id = matches[0]["id"] if matches else str(uuid4())
        return self._save(request, resource_type, resource_id)
