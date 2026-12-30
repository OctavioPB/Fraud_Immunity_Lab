"""
Pydantic event models for internal validation after Avro deserialization.
These are the canonical in-process representations of each event type.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _to_epoch_ms(value: Any) -> Any:  # noqa: ANN401 — pydantic pre-validator
    """
    Convert a datetime to epoch milliseconds; leave anything else untouched.

    fastavro decodes the `timestamp-millis` logical type to a datetime, while
    the rest of the codebase works with integer epoch milliseconds.
    """
    if not isinstance(value, datetime):
        return value
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return (aware - _EPOCH) // timedelta(milliseconds=1)


EpochMillis = Annotated[int, BeforeValidator(_to_epoch_ms)]


class _Event(BaseModel):
    """Validation errors are logged, so they must not quote the event's values."""

    model_config = ConfigDict(hide_input_in_errors=True)


class GeoLocation(BaseModel):
    country: str
    city: str
    lat: float
    lon: float


class TransactionEvent(_Event):
    """Validated in-process representation of a TransactionEvent."""

    transaction_id: str
    account_id: str
    amount: float = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    merchant_id: str
    timestamp: EpochMillis = Field(description="Unix epoch milliseconds")
    channel: str
    metadata: dict[str, str] = Field(default_factory=dict)

    @field_validator("currency")
    @classmethod
    def currency_uppercase(cls, v: str) -> str:
        return v.upper()

    @property
    def is_synthetic(self) -> bool:
        return self.metadata.get("synthetic") == "true"

    @property
    def event_time(self) -> datetime:
        return datetime.utcfromtimestamp(self.timestamp / 1000)


class LoginEvent(_Event):
    """Validated in-process representation of a LoginEvent."""

    session_id: str
    account_id: str
    ip_address: str
    user_agent: str
    geo: GeoLocation
    timestamp: EpochMillis = Field(description="Unix epoch milliseconds")
    success: bool
    failure_reason: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)

    @property
    def is_synthetic(self) -> bool:
        return self.metadata.get("synthetic") == "true"

    @property
    def event_time(self) -> datetime:
        return datetime.utcfromtimestamp(self.timestamp / 1000)


class DeviceEvent(_Event):
    """Validated in-process representation of a DeviceEvent."""

    device_id: str
    account_id: str
    fingerprint: str
    os: str
    app_version: str
    event_type: str
    timestamp: EpochMillis = Field(description="Unix epoch milliseconds")
    metadata: dict[str, str] = Field(default_factory=dict)

    @property
    def is_synthetic(self) -> bool:
        return self.metadata.get("synthetic") == "true"

    @property
    def event_time(self) -> datetime:
        return datetime.utcfromtimestamp(self.timestamp / 1000)
