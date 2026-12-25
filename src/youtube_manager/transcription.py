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
    score_max: int = 10000
    action_mask: int = 2
    timeline_origin_ms: int = 0
    timebase: str = "source_relative_ms"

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
        _integer(self.score_max, MAX_ID)
        if type(self.action_mask) is not int or self.action_mask != 2:
            raise TranscriptionContractError("transcribe_action_required")
        if (type(self.timeline_origin_ms) is not int or self.timeline_origin_ms != 0
                or type(self.timebase) is not str or self.timebase != "source_relative_ms"):
            raise TranscriptionContractError("invalid_timebase")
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


MAX_PAYLOAD_BYTES = 2 * 1024 * 1024
MAX_SPANS = 4096
MAX_WORDS = 25000


def _reject(code):
    raise TranscriptionContractError(code)


def _bounded_json_integer(raw):
    digits = raw.removeprefix("-")
    if len(digits) > 19:
        _reject("invalid_number")
    value = int(raw)
    if not -MAX_ID - 1 <= value <= MAX_ID:
        _reject("invalid_number")
    return value


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _reject("duplicate_key")
        result[key] = value
    return result


def _keys(value, expected):
    if type(value) is not dict or set(value) != set(expected):
        _reject("invalid_fields")


def _interval(value, duration):
    start, end = value["start_ms"], value["end_ms"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= duration:
        _reject("invalid_interval")
    return start, end


def _text(value, maximum):
    if type(value) is not str or not 1 <= len(value) <= maximum or not value.strip():
        _reject("invalid_text")
    if any(ord(c) < 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        _reject("invalid_unicode")


def _array(value, maximum):
    if type(value) is not list or len(value) > maximum:
        _reject("invalid_array")


@dataclass(frozen=True, slots=True)
class ValidatedFixtureTranscript:
    canonical_payload: bytes
    content_sha256: str
    request_key: str

    @property
    def execution_authorized(self):
        return False


def validate_fixture_transcript(request, payload):
    """Validate bounded JSON bytes; no authorization or persistence."""
    if type(request) is not FixtureTranscriptionRequest:
        _reject("invalid_request")
    if type(payload) is not bytes or not 0 < len(payload) <= MAX_PAYLOAD_BYTES:
        _reject("invalid_payload_size")
    # Bound nesting before JSON parsing, ignoring brackets inside strings.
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
            if depth > 12:
                _reject("excessive_depth")
        elif byte in (93, 125):
            depth -= 1
    try:
        result = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_int=_bounded_json_integer,
                            parse_constant=lambda _: _reject("invalid_number"),
                            parse_float=lambda _: _reject("invalid_number"))
    except TranscriptionContractError:
        raise
    except (ValueError, RecursionError):
        raise TranscriptionContractError("invalid_json") from None
    _keys(result, ("request_key", "schema_version", "synthetic", "outcome", "coverage", "segments"))
    if result["request_key"] != request.request_key:
        _reject("request_mismatch")
    if type(result["schema_version"]) is not int or result["schema_version"] != 1 or result["synthetic"] is not True:
        _reject("invalid_schema")
    coverage, segments = result["coverage"], result["segments"]
    _array(coverage, MAX_SPANS)
    _array(segments, MAX_SPANS)
    cursor = 0
    speech = []
    uncertain = False
    for span in coverage:
        _keys(span, ("start_ms", "end_ms", "kind"))
        start, end = _interval(span, request.duration_ms)
        if start != cursor or span["kind"] not in ("speech", "no_speech", "uncertain"):
            _reject("invalid_coverage")
        cursor = end
        if span["kind"] == "speech":
            speech.append((start, end))
        elif span["kind"] == "uncertain":
            uncertain = True
    if cursor != request.duration_ms:
        _reject("incomplete_coverage")
    expected = "transcript_candidate" if speech or uncertain else "no_speech_candidate"
    if result["outcome"] != expected:
        _reject("invalid_outcome")
    span_index = 0
    cursor = speech[0][0] if speech else 0
    total_words = 0
    for index, segment in enumerate(segments):
        _keys(segment, ("index", "start_ms", "end_ms", "language", "text", "status", "words"))
        if type(segment["index"]) is not int or segment["index"] != index:
            _reject("invalid_index")
        start, end = _interval(segment, request.duration_ms)
        if span_index >= len(speech) or start != cursor or end > speech[span_index][1]:
            _reject("segment_coverage_mismatch")
        cursor = end
        if end == speech[span_index][1]:
            span_index += 1
            if span_index < len(speech):
                cursor = speech[span_index][0]
        if segment["language"] != "en" or segment["status"] not in ("clear", "uncertain"):
            _reject("invalid_language_or_status")
        _text(segment["text"], 4096)
        words = segment["words"]
        if words is None:
            continue
        if request.timestamp_granularity != "word":
            _reject("unexpected_word_timing")
        _array(words, MAX_WORDS - total_words)
        if not words:
            _reject("empty_words")
        total_words += len(words)
        previous = start
        tokens = []
        for word_index, word in enumerate(words):
            _keys(word, ("index", "start_ms", "end_ms", "text", "score"))
            if type(word["index"]) is not int or word["index"] != word_index:
                _reject("invalid_word_index")
            ws, we = _interval(word, request.duration_ms)
            if ws < previous or we > end:
                _reject("invalid_word_timing")
            previous = we
            _text(word["text"], 128)
            score = word["score"]
            if score is not None and (type(score) is not int or not 0 <= score <= request.score_max):
                _reject("invalid_score")
            tokens.append(word["text"])
        if "".join(tokens) != segment["text"]:
            _reject("word_text_mismatch")
    if span_index != len(speech):
        _reject("missing_speech")
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(canonical) > MAX_PAYLOAD_BYTES:
        _reject("invalid_payload_size")
    return ValidatedFixtureTranscript(canonical, hashlib.sha256(canonical).hexdigest(),
                                      request.request_key)
