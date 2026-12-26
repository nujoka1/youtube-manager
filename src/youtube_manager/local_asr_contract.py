"""Untrusted local ASR result contract; no I/O, engine invocation or authority."""
from dataclasses import asdict, dataclass
import hashlib
import json
import re

MAX_AUDIO_MS = 600_000
MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_RESULT_BYTES = 1024 * 1024
MAX_SEGMENTS = 2048
MAX_ID = (1 << 63) - 1
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", re.ASCII)
FAILURES = frozenset({"timeout", "cancelled", "model_missing", "model_corrupt",
                      "resource_exhausted", "source_changed", "engine_failed"})


class LocalASRContractError(ValueError):
    """Fixed error code; never exposes raw engine output."""


def _require(condition, code):
    if not condition:
        raise LocalASRContractError(code)


def _integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class LocalASRRequest:
    recording_id: int
    source_sha256: str
    source_byte_count: int
    duration_ms: int
    rights_revision: int
    policy_revision: int
    engine_id: str
    model_sha256: str
    config_sha256: str
    adapter_id: str
    schema_version: int = 1
    language_policy: str = "en"
    timebase: str = "source_relative_ms"

    def __post_init__(self):
        for value in (self.recording_id, self.rights_revision, self.policy_revision):
            _require(_integer(value, 1, MAX_ID), "invalid_identity")
        _require(_integer(self.duration_ms, 1, MAX_AUDIO_MS), "invalid_duration")
        _require(_integer(self.source_byte_count, 1, MAX_SOURCE_BYTES), "invalid_size")
        for value in (self.source_sha256, self.model_sha256, self.config_sha256):
            _require(_digest(value), "invalid_digest")
        for value in (self.engine_id, self.adapter_id):
            _require(type(value) is str and _ID.fullmatch(value) is not None
                     and not value.startswith("fixture-"), "invalid_engine_identity")
        _require(type(self.schema_version) is int and self.schema_version == 1, "invalid_schema")
        _require(type(self.language_policy) is str and self.language_policy == "en",
                 "unsupported_language")
        _require(type(self.timebase) is str and self.timebase == "source_relative_ms",
                 "invalid_timebase")

    @property
    def request_key(self):
        return hashlib.sha256(_canonical(asdict(self))).hexdigest()

    @property
    def execution_authorized(self):
        return False


@dataclass(frozen=True, slots=True)
class LocalASRCandidate:
    request_key: str
    outcome: str
    canonical_payload: bytes
    content_sha256: str

    @property
    def execution_authorized(self):
        return False


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate_key")
        result[key] = value
    return result


def _number(raw):
    _require(len(raw.removeprefix("-")) <= 19, "invalid_number")
    value = int(raw)
    _require(-MAX_ID - 1 <= value <= MAX_ID, "invalid_number")
    return value


def _reject_number(_raw):
    raise LocalASRContractError("invalid_number")


def _fields(value, names):
    _require(type(value) is dict and set(value) == set(names), "invalid_fields")


def _parse(payload):
    _require(type(payload) is bytes and 0 < len(payload) <= MAX_RESULT_BYTES,
             "invalid_payload_size")
    depth = 0
    quoted = escaped = False
    for byte in payload:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            _require(depth <= 8, "excessive_depth")
        elif byte in (93, 125):
            depth -= 1
            _require(depth >= 0, "invalid_json")
    try:
        return json.loads(payload.decode("utf-8"), object_pairs_hook=_unique,
                          parse_int=_number, parse_float=_reject_number,
                          parse_constant=_reject_number)
    except LocalASRContractError:
        raise
    except (ValueError, RecursionError):
        raise LocalASRContractError("invalid_json") from None


def validate_local_asr_result(request, payload):
    """Validate a proposed result, not source bytes, trust, rights or completeness.

    Gaps are unknown, not silence. An empty candidate is uncertain.
    A failed result carries no transcript. No result authorizes promotion.
    """
    _require(type(request) is LocalASRRequest, "invalid_request")
    result = _parse(payload)
    _fields(result, ("schema_version", "request_key", "source_sha256",
                     "outcome", "failure", "segments"))
    _require(type(result["schema_version"]) is int and result["schema_version"] == 1,
             "invalid_schema")
    _require(result["request_key"] == request.request_key, "request_mismatch")
    _require(result["source_sha256"] == request.source_sha256, "source_mismatch")
    segments = result["segments"]
    _require(type(segments) is list and len(segments) <= MAX_SEGMENTS, "invalid_segments")
    outcome, failure = result["outcome"], result["failure"]
    _require(type(outcome) is str, "invalid_outcome")
    if outcome == "failed":
        _require(type(failure) is str and failure in FAILURES and not segments,
                 "invalid_failure")
    else:
        _require(outcome == "candidate" and failure is None, "invalid_outcome")
        previous = 0
        for index, segment in enumerate(segments):
            _fields(segment, ("index", "start_ms", "end_ms", "language", "text"))
            _require(type(segment["index"]) is int and segment["index"] == index,
                     "invalid_index")
            start, end = segment["start_ms"], segment["end_ms"]
            _require(_integer(start, previous, request.duration_ms)
                     and _integer(end, start + 1, request.duration_ms), "invalid_timing")
            previous = end
            _require(segment["language"] == "en", "unsupported_language")
            value = segment["text"]
            _require(type(value) is str and 0 < len(value) <= 4096 and bool(value.strip()),
                     "invalid_text")
            _require(not any(ord(c) < 32 or 127 <= ord(c) <= 159
                             or 0xD800 <= ord(c) <= 0xDFFF for c in value), "invalid_unicode")
        # Neither empty nor nonempty segments prove full audio coverage.
    canonical = _canonical(result)
    _require(len(canonical) <= MAX_RESULT_BYTES, "invalid_payload_size")
    return LocalASRCandidate(request.request_key,
                             "uncertain" if outcome == "candidate" and not segments else outcome,
                             canonical, hashlib.sha256(canonical).hexdigest())
