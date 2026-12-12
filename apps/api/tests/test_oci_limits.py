import pytest

from app.providers.oci import OCIDataScienceProvider


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeLimits:
    def list_services(self, compartment_id, **kwargs):
        return FakeResponse([{"name": "datascience"}])

    def list_limit_definitions(self, compartment_id, service_name, **kwargs):
        return FakeResponse([{"name": "job-count", "description": "Concurrent jobs"}])

    def list_limit_values(self, compartment_id, service_name, **kwargs):
        return FakeResponse([{"name": "job-count", "value": 1000, "scope_type": "REGION"}])

    def get_resource_availability(self, service_name, limit_name, compartment_id, **kwargs):
        return FakeResponse({"available": 5, "used": 2, "limit": 7})


@pytest.mark.asyncio
async def test_oci_limits_discovery_returns_real_tenancy_values():
    provider = OCIDataScienceProvider(
        compartment_id="ocid1.compartment.oc1..c1",
        client=object(), limits_client=FakeLimits(),
    )
    services = await provider.list_limit_services()
    definitions = await provider.list_limit_definitions("datascience")
    values = await provider.list_limit_values("datascience", scope_type="REGION")
    availability = await provider.get_resource_availability("datascience", "job-count")
    assert services[0]["name"] == "datascience"
    assert definitions[0]["name"] == "job-count"
    assert values[0]["value"] == 1000
    assert availability["available"] == 5
