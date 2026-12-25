"""Pending clock observation intent; no execution authority."""

MIGRATION_10 = (
    """CREATE TABLE clock_intent (
        id INTEGER PRIMARY KEY CHECK(id=1),
        token TEXT NOT NULL CHECK(length(token)=32 AND token NOT GLOB '*[^0-9a-f]*'),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    )""",
    """CREATE TRIGGER clock_intent_no_replace BEFORE INSERT ON clock_intent
        WHEN EXISTS (SELECT 1 FROM clock_intent)
        BEGIN SELECT RAISE(ABORT,'clock intent already pending'); END""",
    """CREATE TRIGGER clock_intent_no_update BEFORE UPDATE ON clock_intent
        BEGIN SELECT RAISE(ABORT,'clock intent is immutable'); END""",
)
