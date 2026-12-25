"""Migration 9: inert fixture transcript records; no execution authority."""
from .rights_schema import _digest, _immutable, TRANSCRIBE
from .transcription import MAX_PAYLOAD_BYTES

MIGRATION_9 = (
    f"""CREATE TABLE fixture_transcript (
        request_key TEXT PRIMARY KEY NOT NULL CHECK({_digest('request_key')}),
        admission_job_id INTEGER NOT NULL REFERENCES admission_binding(job_id),
        canonical_request BLOB NOT NULL CHECK(typeof(canonical_request)='blob'
            AND length(canonical_request) BETWEEN 1 AND 8192),
        canonical_payload BLOB NOT NULL CHECK(typeof(canonical_payload)='blob'
            AND length(canonical_payload) BETWEEN 1 AND {MAX_PAYLOAD_BYTES}),
        content_sha256 TEXT NOT NULL CHECK({_digest('content_sha256')}),
        byte_count INTEGER NOT NULL CHECK(typeof(byte_count)='integer'
            AND byte_count=length(canonical_payload)),
        synthetic INTEGER NOT NULL CHECK(typeof(synthetic)='integer' AND synthetic=1),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    )""",
    "CREATE INDEX fixture_transcript_by_admission ON fixture_transcript(admission_job_id)",
    f"""CREATE TRIGGER fixture_transcript_guard BEFORE INSERT ON fixture_transcript
        WHEN NOT EXISTS(SELECT 1 FROM admission_binding b JOIN job j ON j.id=b.job_id
            JOIN runtime_state s ON s.id=1
            WHERE b.job_id=NEW.admission_job_id AND b.requested_actions={TRANSCRIBE}
            AND b.destination_channel_id IS NULL AND j.kind='fixture.admission'
            AND j.state='queued' AND j.policy_revision=b.policy_revision
            AND s.policy_revision=b.policy_revision AND s.emergency_stop=0
            AND EXISTS(SELECT 1 FROM synthetic_harness WHERE id=1))
        BEGIN SELECT RAISE(ABORT,'invalid fixture transcript binding'); END""",
    f"""CREATE TABLE fixture_transcript_event (
        id INTEGER PRIMARY KEY CHECK(id>0),
        timestamp_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        request_key TEXT REFERENCES fixture_transcript(request_key),
        admission_job_id INTEGER REFERENCES admission_binding(job_id),
        operation TEXT NOT NULL CHECK(operation IN ('register','read')),
        outcome TEXT NOT NULL CHECK(outcome IN ('accepted','denied')),
        reason_code TEXT NOT NULL CHECK(reason_code IN
            ('registered','replayed','verified','invalid_request','binding_invalid',
             'admission_denied','conflict','corrupt','missing','persistence_failure')),
        CHECK((outcome='accepted' AND request_key IS NOT NULL AND admission_job_id IS NOT NULL
               AND reason_code IN ('registered','replayed','verified'))
           OR (outcome='denied' AND reason_code NOT IN ('registered','replayed','verified')))
    )""",
    """CREATE TRIGGER fixture_transcript_event_binding_guard
        BEFORE INSERT ON fixture_transcript_event
        WHEN NEW.outcome='accepted' AND (
            NOT EXISTS (SELECT 1 FROM fixture_transcript t
                WHERE t.request_key=NEW.request_key
                AND t.admission_job_id=NEW.admission_job_id)
            OR NOT ((NEW.operation='register' AND NEW.reason_code IN ('registered','replayed'))
                OR (NEW.operation='read' AND NEW.reason_code='verified')))
        BEGIN SELECT RAISE(ABORT,'invalid fixture transcript audit binding'); END""",
    "CREATE INDEX fixture_transcript_event_by_request ON fixture_transcript_event(request_key,id)",
    *_immutable("fixture_transcript"),
    *_immutable("fixture_transcript_event"),
)
