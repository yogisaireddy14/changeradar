import pytest
from pydantic import ValidationError

from app.integrations.schemas import IntegrationCreate
from app.integrations.factory import provider_configuration


@pytest.mark.parametrize("provider", ["github", "gitlab", "bitbucket", "azure_repos"])
def test_supported_integration_provider_schemas(provider):
    payload = IntegrationCreate(provider=provider, name=f"{provider} integration")
    assert payload.provider == provider


def test_unsupported_integration_provider_is_rejected():
    with pytest.raises(ValidationError):
        IntegrationCreate(provider="unsupported", name="Unsupported integration")


def test_provider_configuration_contains_all_supported_source_control_providers():
    providers = provider_configuration()
    assert set(["github", "gitlab", "bitbucket", "azure_repos"]).issubset(providers)
