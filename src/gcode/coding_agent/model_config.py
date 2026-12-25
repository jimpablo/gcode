"""Reads models.json, where the user lists Providers and Models."""

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from gcode.ai.types import Api, Model


class ConfigError(Exception):
    """models.json cannot be used as it is."""


class ModelEntry(BaseModel):
    id: str
    max_tokens: int = Field(default=16384, alias="maxTokens")


class ProviderEntry(BaseModel):
    base_url: str = Field(alias="baseUrl")
    api: Api
    api_key: str = Field(alias="apiKey", repr=False)
    models: list[ModelEntry]


class ModelsFile(BaseModel):
    # An error message must not show the file's content: it can hold a key
    model_config = ConfigDict(hide_input_in_errors=True)

    providers: dict[str, ProviderEntry]


def select_model(name: str | None = None) -> Model:
    """Find a Model by its "provider/model-id" name, or take the first one listed."""
    path = _gcode_home() / "models.json"
    try:
        config = ModelsFile.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as error:
        raise ConfigError(f"Cannot use {path}: {error}") from error

    # Split at the first slash only: a model id can have slashes of its own
    wanted_provider, _, wanted_id = (name or "").partition("/")
    for provider_name, provider in config.providers.items():
        for entry in provider.models:
            is_wanted = provider_name == wanted_provider and entry.id == wanted_id
            if name is None or is_wanted:
                return Model(
                    provider=provider_name,
                    id=entry.id,
                    api=provider.api,
                    base_url=provider.base_url,
                    api_key=_resolve_api_key(provider.api_key),
                    max_tokens=entry.max_tokens,
                )
    raise ConfigError(f"{path} does not list {name or 'any models'}")


def _gcode_home() -> Path:
    """The folder for gcode's settings: ~/.gcode, unless GCODE_HOME names another."""
    return Path(os.environ.get("GCODE_HOME") or Path.home() / ".gcode")


def _resolve_api_key(api_key: str) -> str:
    """Turn "$NAME" into the value of that environment variable."""
    if not api_key.startswith("$"):
        return api_key
    name = api_key[1:]
    value = os.environ.get(name)
    if not value:
        raise ConfigError(f"The environment variable {name} is not set")
    return value
