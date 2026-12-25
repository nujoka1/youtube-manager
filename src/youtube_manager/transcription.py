"""Pure fixture transcription request identity; never grants execution."""
from dataclasses import dataclass, asdict
import hashlib
import json
import re

MAX_DURATION_MS = 21_600_000
MAX_ID = (1 << 63) - 1
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", re.ASCII)


class TranscriptionContractError(ValueError):
    """Fixed-code contract rejection."""


def _integer(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise TranscriptionContractError("invalid_integer")


def _digest(value):
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise TranscriptionContractError("invalid_digest")


def _identifier(value):
    if type(value) is not str or _IDENTIFIER.fullmatch(value) is None:
        raise TranscriptionContractError("invalid_identifier")


@dataclass(frozen=True, slots=True)
class FixtureTranscriptionRequest:
    admission_job_id: int
    recording_id: int
    source_sha256: str
    source_byte_count: int
    rights_revision: int
    policy_revision: int
    duration_ms: int
    adapter_id: str
    engine_id: str
    model_id: str
    model_sha256: str
    config_sha256: str
    normalization_version: str
    timestamp_granularity: str
    schema_version: int = 1
    synthetic: bool = True
    language_policy: str = "en"

    def __post_init__(self):
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise TranscriptionContractError("unsupported_schema")
        if self.synthetic is not True:
            raise TranscriptionContractError("fixture_required")
        for value in (self.admission_job_id, self.recording_id,
                      self.source_byte_count, self.rights_revision,
                      self.policy_revision):
            _integer(value, MAX_ID)
        _integer(self.duration_ms, MAX_DURATION_MS)
        for value in (self.source_sha256, self.model_sha256, self.config_sha256):
            _digest(value)
        for value in (self.adapter_id, self.engine_id, self.model_id,
                      self.normalization_version):
            _identifier(value)
        for value in (self.adapter_id, self.engine_id, self.model_id):
            if not value.startswith("fixture-"):
                raise TranscriptionContractError("fixture_provenance_required")
        if type(self.language_policy) is not str or self.language_policy != "en":
            raise TranscriptionContractError("unsupported_language_policy")
        if type(self.timestamp_granularity) is not str or self.timestamp_granularity not in ("segment", "word"):
            raise TranscriptionContractError("invalid_granularity")

    @property
    def execution_authorized(self):
        return False

    def canonical_bytes(self):
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")

    @property
    def request_key(self):
        return hashlib.sha256(self.canonical_bytes()).hexdigest()
