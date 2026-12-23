"""Migration 8: immutable fixture-only admission bindings and decision events."""
from .rights_schema import _immutable, _digest, _channel, CHANNEL_ACTIONS, ALL_ACTIONS

ADMISSION_KIND = "fixture.admission"
KEY_PREFIX = "fixture.admission:"
REASONS = (
    "registered", "registration_replayed", "admitted", "replayed", "fixture_eligible",
    "invalid_request", "clock_invalid", "clock_rollback", "emergency_stop", "stale_policy",
    "unknown_fixture_recording", "rights_missing", "invalid_history", "rights_revoked",
    "stale_revision", "rights_not_yet_valid", "rights_expired", "actions_not_granted",
    "channel_mismatch", "evidence_invalid", "database_or_harness_invalid", "storage_invalid",
    "store_mismatch", "job_missing", "binding_invalid", "job_inactive", "dependency_invalid",
    "registration_conflict", "persistence_failure",
)
_REASON_SQL = ",".join("'"+reason+"'" for reason in REASONS)

MIGRATION_8 = (
    """CREATE TABLE fixture_store (
        id INTEGER PRIMARY KEY CHECK(id=1),
        device INTEGER NOT NULL CHECK(typeof(device)='integer' AND device>=0),
        inode INTEGER NOT NULL CHECK(typeof(inode)='integer' AND inode>0)
    )""",
    f"""CREATE TABLE admission_binding (
        job_id INTEGER PRIMARY KEY REFERENCES job(id),
        recording_id INTEGER NOT NULL REFERENCES recording(id),
        source_sha256 TEXT NOT NULL REFERENCES source_blob(sha256) CHECK({_digest('source_sha256')}),
        byte_count INTEGER NOT NULL CHECK(typeof(byte_count)='integer' AND byte_count>0),
        rights_revision INTEGER NOT NULL,
        policy_revision INTEGER NOT NULL REFERENCES policy_revision(revision),
        requested_actions INTEGER NOT NULL CHECK(typeof(requested_actions)='integer'
            AND requested_actions BETWEEN 1 AND {ALL_ACTIONS}),
        destination_channel_id TEXT CHECK(destination_channel_id IS NULL OR ({_channel('destination_channel_id')})),
        FOREIGN KEY(recording_id,rights_revision) REFERENCES rights_revision(recording_id,revision),
        CHECK(((requested_actions & {CHANNEL_ACTIONS})=0 AND destination_channel_id IS NULL)
           OR ((requested_actions & {CHANNEL_ACTIONS})<>0 AND destination_channel_id IS NOT NULL))
    )""",
    """CREATE TRIGGER admission_binding_guard BEFORE INSERT ON admission_binding
       WHEN NOT EXISTS (SELECT 1 FROM job j JOIN recording r ON r.id=NEW.recording_id
            JOIN source_blob b ON b.sha256=r.source_sha256
            WHERE j.id=NEW.job_id AND j.kind='fixture.admission'
            AND j.subject_id='synthetic:recording:'||r.id
            AND j.policy_revision=NEW.policy_revision AND b.sha256=NEW.source_sha256
            AND b.byte_count=NEW.byte_count AND j.state='queued'
            AND EXISTS(SELECT 1 FROM synthetic_harness WHERE id=1)
            AND EXISTS(SELECT 1 FROM fixture_store WHERE id=1))
       BEGIN SELECT RAISE(ABORT,'invalid fixture admission binding'); END""",
    f"""CREATE TABLE admission_event (
        id INTEGER PRIMARY KEY CHECK(id>0),
        timestamp_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        operation TEXT NOT NULL CHECK(operation IN ('register','admit','recheck')),
        recording_id INTEGER CHECK(recording_id IS NULL OR (typeof(recording_id)='integer' AND recording_id>0)),
        job_id INTEGER REFERENCES job(id),
        outcome TEXT NOT NULL CHECK(outcome IN ('eligible','denied')),
        reason_code TEXT NOT NULL CHECK(reason_code IN ({_REASON_SQL})),
        CHECK((outcome='eligible' AND reason_code IN ('registered','registration_replayed','admitted','replayed','fixture_eligible'))
           OR (outcome='denied' AND reason_code NOT IN ('registered','registration_replayed','admitted','replayed','fixture_eligible')))
    )""",
    "CREATE INDEX admission_event_by_job ON admission_event(job_id,id)",
    *_immutable("fixture_store"),
    *_immutable("admission_binding"),
    *_immutable("admission_event"),
)
