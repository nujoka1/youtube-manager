"""Validated policy configuration; no authority to enable external actions."""
from dataclasses import dataclass
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class Mode(StrEnum):
    OFF = "OFF"
    PROCESS_ONLY = "PROCESS_ONLY"
    PRIVATE_TEST = "PRIVATE_TEST"
    SUPERVISED = "SUPERVISED"
    AUTONOMOUS = "AUTONOMOUS"


class ConfigurationError(ValueError):
    """Invalid or unsupported governance state."""


@dataclass(frozen=True)
class Policy:
    revision: int
    language: str
    timezone: str | None
    shorts_per_day: int
    long_videos_per_week: int
    daily_ai_budget_usd_cents: int | None

    def __post_init__(self) -> None:
        for field, minimum in (("revision", 1), ("shorts_per_day", 0),
                               ("long_videos_per_week", 0)):
            value = getattr(self, field)
            if type(value) is not int or value < minimum:
                raise ConfigurationError(f"Invalid {field}")
        if self.language != "en":
            raise ConfigurationError("Only English is supported in this stage")
        if self.timezone is not None:
            if not isinstance(self.timezone, str):
                raise ConfigurationError("Invalid timezone")
            try:
                ZoneInfo(self.timezone)
            except (ValueError, ZoneInfoNotFoundError) as exc:
                raise ConfigurationError("Invalid timezone") from exc
        budget = self.daily_ai_budget_usd_cents
        if budget is not None and (type(budget) is not int or budget < 0):
            raise ConfigurationError("Invalid AI budget")


@dataclass(frozen=True)
class RuntimeState:
    mode: Mode
    emergency_stop: bool
    policy: Policy

    def __post_init__(self) -> None:
        if self.mode is not Mode.OFF:
            raise ConfigurationError("Mode elevation is not implemented")
        if type(self.emergency_stop) is not bool:
            raise ConfigurationError("Invalid emergency stop")

    def status(self) -> dict:
        return {
            "stage": "foundation",
            "mode": self.mode.value,
            "emergency_stop": self.emergency_stop,
            "policy_revision": self.policy.revision,
            "publishing_enabled": False,
            "paid_calls_enabled": False,
            "processing_enabled": False,
            "timezone_configured": self.policy.timezone is not None,
            "ai_budget_configured": self.policy.daily_ai_budget_usd_cents is not None,
        }
