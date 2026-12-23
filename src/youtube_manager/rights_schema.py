"""Migration 6: inert, immutable recording and rights ledger.

UTC validity bounds are Unix milliseconds. The bitmask is a closed six-bit
action set; it confers no execution authority. No I/O or rights evaluation.
"""
# Action bits are independent, not hierarchical.
RETAIN = 1
TRANSCRIBE = 2
DERIVE = 4
PRIVATE_UPLOAD = 8
PUBLIC_DISTRIBUTION = 16
MONETIZE = 32
ALL_ACTIONS = 63
CHANNEL_ACTIONS = PRIVATE_UPLOAD | PUBLIC_DISTRIBUTION | MONETIZE


def _token(column: str) -> str:
    return (f"typeof({column})='text' AND length({column}) BETWEEN 1 AND 128 "
            f"AND substr({column},1,1) GLOB '[A-Za-z0-9]' "
            f"AND {column} NOT GLOB '*[^A-Za-z0-9_.:-]*' "
            f"AND instr({column},char(0))=0")


def _digest(column: str) -> str:
    return (f"typeof({column})='text' AND length({column})=64 "
            f"AND {column} NOT GLOB '*[^0-9a-f]*' AND instr({column},char(0))=0")


def _channel(column: str) -> str:
    return (f"typeof({column})='text' AND length({column})=24 "
            f"AND substr({column},1,2)='UC' "
            f"AND {column} NOT GLOB '*[^A-Za-z0-9_-]*' "
            f"AND instr({column},char(0))=0")


def _immutable(table: str) -> tuple[str, str]:
    return tuple(
        f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
        "BEGIN SELECT RAISE(ABORT,'immutable intake ledger'); END"
        for verb in ("UPDATE", "DELETE")
    )


MIGRATION_6 = (
    f"""CREATE TABLE source_blob (
        sha256 TEXT PRIMARY KEY NOT NULL CHECK({_digest('sha256')}),
        byte_count INTEGER NOT NULL CHECK(typeof(byte_count)='integer' AND byte_count>0),
        storage_ref TEXT NOT NULL UNIQUE CHECK(storage_ref='sha256/'||sha256),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    )""",
    f"""CREATE TABLE recording (
        id INTEGER PRIMARY KEY CHECK(id>0),
        registration_key TEXT NOT NULL UNIQUE CHECK({_token('registration_key')}),
        source_sha256 TEXT NOT NULL REFERENCES source_blob(sha256),
        language TEXT NOT NULL CHECK(language='en'),
        provenance_ref TEXT NOT NULL CHECK({_token('provenance_ref')}),
        origin_kind TEXT NOT NULL CHECK(origin_kind IN ('local_original','retained_youtube_original')),
        actor_ref TEXT NOT NULL CHECK({_token('actor_ref')}),
        correlation_id TEXT NOT NULL CHECK({_token('correlation_id')}),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    )""",
    "CREATE INDEX recording_by_source ON recording(source_sha256,id)",
    f"""CREATE TABLE rights_revision (
        recording_id INTEGER NOT NULL REFERENCES recording(id),
        revision INTEGER NOT NULL CHECK(typeof(revision)='integer' AND revision>0),
        lineage INTEGER NOT NULL CHECK(typeof(lineage)='integer' AND lineage>0),
        disposition TEXT NOT NULL CHECK(disposition IN ('grant','revoke')),
        evidence_ref TEXT NOT NULL CHECK({_token('evidence_ref')}),
        evidence_sha256 TEXT NOT NULL CHECK({_digest('evidence_sha256')}),
        reviewer_ref TEXT NOT NULL CHECK({_token('reviewer_ref')}),
        actor_ref TEXT NOT NULL CHECK({_token('actor_ref')}),
        correlation_id TEXT NOT NULL CHECK({_token('correlation_id')}),
        valid_from_ms INTEGER,
        expires_at_ms INTEGER,
        allowed_actions INTEGER NOT NULL CHECK(typeof(allowed_actions)='integer'
            AND allowed_actions BETWEEN 0 AND {ALL_ACTIONS}),
        destination_channel_id TEXT CHECK(destination_channel_id IS NULL OR ({_channel('destination_channel_id')})),
        policy_revision INTEGER NOT NULL REFERENCES policy_revision(revision),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        PRIMARY KEY(recording_id,revision),
        CHECK((disposition='grant' AND typeof(valid_from_ms)='integer'
            AND typeof(expires_at_ms)='integer' AND valid_from_ms>=0
            AND expires_at_ms>valid_from_ms AND expires_at_ms<=253402300799999
            AND allowed_actions>0
            AND (((allowed_actions & {CHANNEL_ACTIONS})=0 AND destination_channel_id IS NULL)
              OR ((allowed_actions & {CHANNEL_ACTIONS})<>0 AND destination_channel_id IS NOT NULL)))
            OR (disposition='revoke' AND valid_from_ms IS NULL AND expires_at_ms IS NULL
            AND allowed_actions=0 AND destination_channel_id IS NULL))
    )""",
    """CREATE TRIGGER rights_revision_sequence BEFORE INSERT ON rights_revision
        WHEN NEW.revision<>COALESCE((SELECT MAX(revision)+1 FROM rights_revision
             WHERE recording_id=NEW.recording_id),1)
          OR (NEW.revision=1 AND (NEW.lineage<>1 OR NEW.disposition<>'grant'))
          OR (NEW.revision>1 AND NOT EXISTS (
             SELECT 1 FROM rights_revision p WHERE p.recording_id=NEW.recording_id
             AND p.revision=NEW.revision-1 AND (
                (p.disposition='grant' AND NEW.lineage=p.lineage)
                OR (p.disposition='revoke' AND NEW.disposition='grant' AND NEW.lineage=p.lineage+1))))
        BEGIN SELECT RAISE(ABORT,'invalid rights revision sequence'); END""",
    f"""CREATE TABLE intake_event (
        id INTEGER PRIMARY KEY CHECK(id>0),
        timestamp_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        recording_id INTEGER NOT NULL REFERENCES recording(id),
        event_type TEXT NOT NULL CHECK(event_type='registered'),
        actor_ref TEXT NOT NULL CHECK({_token('actor_ref')}),
        correlation_id TEXT NOT NULL CHECK({_token('correlation_id')}),
        UNIQUE(recording_id,event_type)
    )""",
    f"""CREATE TABLE rights_event (
        id INTEGER PRIMARY KEY CHECK(id>0),
        timestamp_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        recording_id INTEGER NOT NULL,
        revision INTEGER NOT NULL,
        event_type TEXT NOT NULL CHECK(event_type IN ('grant','revoke')),
        actor_ref TEXT NOT NULL CHECK({_token('actor_ref')}),
        correlation_id TEXT NOT NULL CHECK({_token('correlation_id')}),
        FOREIGN KEY(recording_id,revision) REFERENCES rights_revision(recording_id,revision),
        UNIQUE(recording_id,revision)
    )""",
    """CREATE TRIGGER recording_event_insert AFTER INSERT ON recording
        BEGIN INSERT INTO intake_event(recording_id,event_type,actor_ref,correlation_id)
        VALUES(NEW.id,'registered',NEW.actor_ref,NEW.correlation_id); END""",
    """CREATE TRIGGER rights_event_insert AFTER INSERT ON rights_revision
        BEGIN INSERT INTO rights_event(recording_id,revision,event_type,actor_ref,correlation_id)
        VALUES(NEW.recording_id,NEW.revision,NEW.disposition,NEW.actor_ref,NEW.correlation_id); END""",
    *_immutable("source_blob"),
    *_immutable("recording"),
    *_immutable("rights_revision"),
    *_immutable("intake_event"),
    *_immutable("rights_event"),
)


# Persist observed time across evaluator restarts. No clock reset API.
MIGRATION_7 = (
    """CREATE TABLE rights_clock (
        id INTEGER PRIMARY KEY CHECK(id=1),
        high_water_ms INTEGER NOT NULL CHECK(typeof(high_water_ms)='integer'
            AND high_water_ms BETWEEN 0 AND 253402300799999)
    )""",
    "INSERT INTO rights_clock(id,high_water_ms) VALUES(1,0)",
    """CREATE TRIGGER rights_clock_monotonic BEFORE UPDATE ON rights_clock
       WHEN NEW.id<>OLD.id OR NEW.high_water_ms<OLD.high_water_ms
       BEGIN SELECT RAISE(ABORT,'rights clock cannot move backwards'); END""",
    """CREATE TRIGGER rights_clock_no_delete BEFORE DELETE ON rights_clock
       BEGIN SELECT RAISE(ABORT,'rights clock cannot be deleted'); END""",
)
