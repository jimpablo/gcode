"""Reads models.json, where the user lists Providers and Models."""

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from gcode.ai.types import Api, Model
from gcode.coding_agent.paths import gcode_home

# Said after a reply that reached the length limit
CUT_OFF_HINT = (
    "The answer was cut off because it got too long. "
    "To allow longer ones, raise maxTokens in models.json."
)


class ConfigError(Exception):
    """models.json cannot be used as it is."""


class ModelEntry(BaseModel):
    id: str = Field(min_length=1)
    max_tokens: int = Field(default=16384, gt=0, alias="maxTokens")


class ProviderEntry(BaseModel):
    base_url: str = Field(min_length=1, alias="baseUrl")
    api: Api
    api_key: str = Field(min_length=1, alias="apiKey", repr=False)
    models: list[ModelEntry]


class ModelsFile(BaseModel):
    # An error message must not show the file's content: it can hold a key
    model_config = ConfigDict(hide_input_in_errors=True)

    providers: dict[str, ProviderEntry]


def list_models() -> list[str]:
    """Name every Model in models.json, the way `select_model` takes it."""
    config = _read_models_file(_models_path())
    names = []
    for provider_name, provider in config.providers.items():
        for entry in provider.models:
            names.append(f"{provider_name}/{entry.id}")
    return names


def select_model(name: str | None = None) -> Model:
    """Find a Model by its "provider/model-id" name, or take the first one listed."""
    path = _models_path()
    config = _read_models_file(path)

    # Split at the first slash only: a model id can have slashes of its own
    wanted = None if name is None else name.split("/", 1)
    for provider_name, provider in config.providers.items():
        for entry in provider.models:
            if wanted is None or wanted == [provider_name, entry.id]:
                return Model(
                    provider=provider_name,
                    id=entry.id,
                    api=provider.api,
                    base_url=provider.base_url,
                    api_key=_resolve_api_key(provider.api_key),
                    max_tokens=entry.max_tokens,
                )
    raise ConfigError(f"{path} does not list {name or 'any models'}")


def _models_path() -> Path:
    return gcode_home() / "models.json"


def _read_models_file(path: Path) -> ModelsFile:
    try:
        return ModelsFile.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as error:
        raise ConfigError(f"Cannot use {path}: {error}") from error


def _resolve_api_key(api_key: str) -> str:
    """Turn "$NAME" into the value of that environment variable."""
    if not api_key.startswith("$"):
        return api_key
    name = api_key[1:]
    value = os.environ.get(name)
    if not value:
        raise ConfigError(f"The environment variable {name} is not set")
    return value
