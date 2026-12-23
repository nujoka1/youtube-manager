# YTM-003D — Completed-file fixture intake and content-addressed storage
2026-12-23 | Linux isolated offline fixtures | Application OFF

## Internal API and boundary
intake.initialize_fixture_root creates a fresh absolute synthetic-* root
with owner-private staging, ready, parts, sha256 directories and a fixed
fixture marker. Existing roots cannot be adopted. No real source/archive
configuration, automatic watcher, API/CLI intake route or media decoding.
The producer contract is to write, close/fsync, and move a file from staging
into ready on the same filesystem before making an explicit Completion
declaration (synthetic filename with allowed video extension, positive byte
count and expected lowercase SHA-256). The producer handoff is not automated;
a file extension is only a type hint and the declaration does not authenticate
the producer. Byte fixtures are not actual video evidence.

ingest_fixture(root, completion, limits) requires explicit maximum byte count
and disk reserve. File copying is bounded by the declared length and 1 MiB
chunks. Source descriptor and name identity/size/mtime/ctime/link count are
checked before and after copying and before publication; symlinks (including
root/intermediate directory components), traversal, nonregular files, hardlink
sources and unsafe permissions deny. File opens are no-follow/nonblocking.
Root, marker and subdirectories are owner-private and same filesystem.
All cooperating operations use a bounded Linux flock on marker (5-second
acquisition timeout), serializing publication and recovery in one fixture root.

Stage bytes in a cryptographically named exclusive 0600 part, verify
declared digest and size, fsync, independently reopen/hash the staged bytes,
then publish by digest using atomic no-clobber hard link. No runtime ctypes
or shell dependency is introduced. Sync destination directory before
unlinking only the invocation's own temp and syncing parts directory.
Retain linked part if final fsync fails, or if process is killed. Existing
objects must independently match size/digest and safe link count; a reused
object also requires original bytes matching the declaration. A two-link
object is accepted only if exactly one matching part inode is found in a
bounded scan (crash between link and unlink); no automatic orphan deletion.
No source/original or existing object is modified or deleted by intake.

verify_fixture_object independently verifies managed bytes. Recovery inventory
is bounded by configured scan_limit, returns partial/truncated status, counts
part/unexpected entries and lists candidate object digests. No DB orphan
determination, retention cleanup or DB registration is done. 003E will bind
verified storage identity into the rights/recording/admission transaction.
The filesystem and DB cannot share an atomic transaction.

## Scope and limitations
This assumes Linux, trustworthy local OS account, producer and all writers
respect the protected roots and advisory lock. A marker/prefix is a fixture
safety boundary, not authentication or resistance to malicious same-UID
writers. Directory fsync/link behavior validated on scratch filesystem, not
every filesystem or power-loss scenario. Free space is checked before and
during writes and after sync; unrelated allocations, filesystem metadata and
quota races are not globally reserved. Root initialization failure may leave
a partial directory and requires explicit operator inspection, not adoption.
Time/byte/scan bounds are configurable, not production capacity targets.
No real account, processing, download, rights clearance, watcher, source
retention policy, live media verification or production deployment enabled.

## Executed evidence
Pre-change 61 repository blobs matched at 4d6fd923 and baseline 121 tests
passed. Added 19 test methods: verified replay and shared bytes; fresh-root
guard; explicit completion; input/size/hash/limit denial; symlink and
intermediate path checks; nonregular/hardlink source denial; changed source;
multi-chunk copy; corrupt existing objects; unsafe object links; simulated
disk full/partial write; injected no-clobber race; five concurrent ingests;
actual subprocess termination before and after atomic publication (exit
73/74), replay/recovery; failed directory fsync retention/replay; bounded
inventory/missing object; permissions and marker. An initial test asserted
the wrong denial code when both source and destination shared a hardlink;
corrected fixture to isolate the destination link case and reran.

- Python 3.12.16 / SQLite 3.55.0 full offline gate: 140 tests, static policy,
  wheel build, isolated install, pip check and installed CLI smoke passed.
- Python 3.13.5 / SQLite 3.46.1 source-only gate: 140 tests and static policy
  passed; packaging not run.
- [3.12 report](evidence/YTM-003D-python312.json)
- [3.13 report](evidence/YTM-003D-python313.json)

Hosted 003C run 51288443885 failed all four matrix jobs after approximately
2–3 seconds, with no steps and empty runner names; one job log retrieval
returned 404 BlobNotFound. This repeats the prior 003B failure pattern.
No verified root cause; hosted qualification is blocked pending diagnostics,
not a demonstrated software failure or pass. 003D hosted run not yet verified.
Next: 003E offline admission integration and audit.
