"""Data contracts and configuration."""

from dataclasses import dataclass
from os import environ
from pathlib import Path
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ROUTE_VERSIONS = {"stable-v1", "candidate-v2"}


class TicketInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=4000)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    category: Literal["billing", "access", "technical", "general"]
    priority: Literal["normal", "urgent"]


class ModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    decision: Decision | None


@dataclass(frozen=True)
class Settings:
    db: Path = Path("var/relay.sqlite3")
    scenario: str = "normal"
    timeout_seconds: float = 0.2
    lease_seconds: float = 5.0
    retry_base_seconds: float = 0.1
    max_attempts: int = 3
    poll_seconds: float = 0.1
    route_version: str = "stable-v1"
    ollama_model: str | None = None

    def __post_init__(self) -> None:
        if self.scenario not in {"normal", "flaky", "outage"}:
            raise ValueError("RELAY_SCENARIO must be normal, flaky, or outage")
        if not (0 < self.timeout_seconds <= 60):
            raise ValueError("RELAY_TIMEOUT_SECONDS must be in (0, 60]")
        if not (2 * self.timeout_seconds < self.lease_seconds <= 300):
            raise ValueError("RELAY_LEASE_SECONDS must exceed twice the timeout, up to 300")
        if not (0 < self.retry_base_seconds <= 60 and 1 <= self.max_attempts <= 8):
            raise ValueError("Retry base must be in (0, 60] and max attempts in [1, 8]")
        if not (0 < self.poll_seconds <= 60):
            raise ValueError("RELAY_POLL_SECONDS must be in (0, 60]")
        if self.route_version not in ROUTE_VERSIONS:
            raise ValueError("RELAY_ROUTE_VERSION must be stable-v1 or candidate-v2")
        if self.ollama_model:
            if self.scenario != "normal":
                raise ValueError("Ollama mode cannot be combined with simulated faults")
            if (
                len(self.ollama_model) > 160
                or re.fullmatch(r"[a-zA-Z0-9._:/-]+", self.ollama_model) is None
                or "cloud" in self.ollama_model.casefold()
            ):
                raise ValueError("Use the tag of an installed local Ollama model, not cloud models")

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db=Path(environ.get("RELAY_DB", "var/relay.sqlite3")),
            scenario=environ.get("RELAY_SCENARIO", "normal"),
            timeout_seconds=float(environ.get("RELAY_TIMEOUT_SECONDS", "0.2")),
            lease_seconds=float(environ.get("RELAY_LEASE_SECONDS", "5")),
            retry_base_seconds=float(environ.get("RELAY_RETRY_BASE_SECONDS", "0.1")),
            max_attempts=int(environ.get("RELAY_MAX_ATTEMPTS", "3")),
            poll_seconds=float(environ.get("RELAY_POLL_SECONDS", "0.1")),
            route_version=environ.get("RELAY_ROUTE_VERSION", "stable-v1"),
            ollama_model=environ.get("RELAY_OLLAMA_MODEL") or None,
        )
