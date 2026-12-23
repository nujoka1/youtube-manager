"""Isolated filesystem fixture tests, including actual subprocess death."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import errno
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from youtube_manager import intake
from youtube_manager.intake import (Completion, IntakeError, Limits, ingest_fixture,
    initialize_fixture_root, scan_fixture_recovery, verify_fixture_object)


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)/"synthetic-root"
        initialize_fixture_root(self.root)
        self.limits = Limits(4*1024*1024,0,100)
        self.data = b"synthetic media fixture\x00"*200

    def ready(self, name="synthetic-recording.mp4", data=None):
        data = self.data if data is None else data
        staging = self.root/"staging"/name
        with staging.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.rename(staging,self.root/"ready"/name)
        return Completion(name,len(data),hashlib.sha256(data).hexdigest())

    def ingest(self, claim=None, limits=None):
        return ingest_fixture(self.root,claim or self.ready(),limits or self.limits)

    def test_fresh_copy_and_verified_replay(self):
        claim=self.ready()
        result=self.ingest(claim)
        self.assertFalse(result.reused)
        obj=self.root/result.storage_ref
        self.assertEqual(obj.read_bytes(),self.data)
        self.assertEqual(obj.stat().st_mode & 0o777,0o600)
        self.assertEqual((self.root/"ready"/claim.ready_name).read_bytes(),self.data)
        self.assertTrue(self.ingest(claim).reused)
        self.assertTrue(verify_fixture_object(self.root,claim.sha256,claim.byte_count,self.limits))
        self.assertEqual(scan_fixture_recovery(self.root,self.limits).temporary_count,0)

    def test_distinct_sources_identical_bytes(self):
        first=self.ready()
        second=self.ready("synthetic-other.mov")
        self.assertFalse(self.ingest(first).reused)
        self.assertTrue(self.ingest(second).reused)
        self.assertEqual(len(list((self.root/"sha256").iterdir())),1)

    def test_never_adopt_existing_or_ordinary_root(self):
        with self.assertRaises(IntakeError):
            initialize_fixture_root(self.root)
        ordinary=Path(self.tmp.name)/"synthetic-ordinary"
        ordinary.mkdir(mode=0o700)
        claim=self.ready()
        with self.assertRaises(IntakeError):
            ingest_fixture(ordinary,claim,self.limits)
        with self.assertRaises(IntakeError):
            initialize_fixture_root(Path(self.tmp.name)/"ordinary")

    def test_only_explicit_ready_declaration(self):
        name="synthetic-file.mp4"
        (self.root/"staging"/name).write_bytes(self.data)
        claim=Completion(name,len(self.data),hashlib.sha256(self.data).hexdigest())
        with self.assertRaises(IntakeError):
            self.ingest(claim)
        self.assertFalse(list((self.root/"sha256").iterdir()))

    def test_invalid_names_claims_and_limits(self):
        sha=hashlib.sha256(self.data).hexdigest()
        for name in ("../synthetic-a.mp4","/synthetic-a.mp4","synthetic-a.sh",
                     "other.mp4","synthetic-a.mp4\x00","synthetic-a/x.mp4"):
            with self.subTest(name=name),self.assertRaises(IntakeError):
                Completion(name,len(self.data),sha)
        for size in (0,True,-1):
            with self.assertRaises(IntakeError):
                Completion("synthetic-a.mp4",size,sha)
        for args in ((0,0),(1,-1),(1,0,0),(1,0,10001)):
            with self.assertRaises(IntakeError):
                Limits(*args)
        with self.assertRaises(IntakeError):
            Completion("synthetic-a.mp4",len(self.data),"A"*64)

    def test_missing_size_hash_and_oversize(self):
        claim=self.ready()
        for bad in (Completion(claim.ready_name,claim.byte_count+1,claim.sha256),
                    Completion(claim.ready_name,claim.byte_count,"b"*64)):
            with self.assertRaises(IntakeError):
                self.ingest(bad)
        with self.assertRaisesRegex(IntakeError,"oversize"):
            self.ingest(claim,Limits(claim.byte_count-1,0))
        self.assertFalse(list((self.root/"sha256").iterdir()))
        self.assertFalse(list((self.root/"parts").iterdir()))

    def test_symlinked_root_intermediate_and_ready_directory(self):
        claim=self.ready()
        link=Path(self.tmp.name)/"synthetic-link"
        link.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(IntakeError):
            ingest_fixture(link,claim,self.limits)
        parent_link=Path(self.tmp.name)/"link"
        parent_link.symlink_to(Path(self.tmp.name),target_is_directory=True)
        with self.assertRaises(IntakeError):
            ingest_fixture(parent_link/self.root.name,claim,self.limits)
        (self.root/"ready").rename(self.root/"ready-old")
        (self.root/"ready").symlink_to(self.root/"ready-old",target_is_directory=True)
        with self.assertRaises(IntakeError):
            self.ingest(claim)

    def test_nonregular_symlink_hardlink_and_fifo(self):
        claim=self.ready()
        path=self.root/"ready"/claim.ready_name
        original=path.with_name("original")
        path.rename(original)
        for kind in ("symlink","hardlink","fifo","directory"):
            with self.subTest(kind=kind):
                if kind=="symlink":
                    path.symlink_to(original)
                elif kind=="hardlink":
                    os.link(original,path)
                elif kind=="fifo":
                    os.mkfifo(path)
                else:
                    path.mkdir()
                with self.assertRaises(IntakeError):
                    self.ingest(claim)
                path.rmdir() if kind=="directory" else path.unlink()
        self.assertEqual(original.read_bytes(),self.data)

    def test_changed_source_rejected(self):
        claim=self.ready()
        real=intake._hash_fd
        def mutate(fd,expected,**kwargs):
            result=real(fd,expected,**kwargs)
            if kwargs.get("dest") is not None:
                (self.root/"ready"/claim.ready_name).write_bytes(b"x"*claim.byte_count)
            return result
        with patch.object(intake,"_hash_fd",side_effect=mutate):
            with self.assertRaisesRegex(IntakeError,"file_changed"):
                self.ingest(claim)
        self.assertFalse(list((self.root/"sha256").iterdir()))

    def test_large_stream_multiple_chunks(self):
        data=b"z"*(2*1024*1024+17)
        claim=self.ready(data=data)
        self.assertEqual((self.root/self.ingest(claim).storage_ref).read_bytes(),data)

    def test_corrupt_existing_never_overwritten(self):
        claim=self.ready()
        target=self.root/"sha256"/claim.sha256
        target.write_bytes(b"x"*claim.byte_count)
        target.chmod(0o600)
        with self.assertRaisesRegex(IntakeError,"object_integrity_failure"):
            self.ingest(claim)
        with self.assertRaises(IntakeError):
            verify_fixture_object(self.root,claim.sha256,claim.byte_count,self.limits)
        self.assertEqual(target.read_bytes(),b"x"*claim.byte_count)

    def test_existing_symlink_and_unrelated_hardlink(self):
        claim=self.ready()
        target=self.root/"sha256"/claim.sha256
        original=self.root/"ready"/claim.ready_name
        target.symlink_to(original)
        with self.assertRaises(IntakeError):
            self.ingest(claim)
        target.unlink()
        unrelated=self.root/"staging"/"unrelated"
        unrelated.write_bytes(self.data)
        unrelated.chmod(0o600)
        os.link(unrelated,target)
        with self.assertRaisesRegex(IntakeError,"unsafe_object_links"):
            self.ingest(claim)

    def test_disk_space_and_partial_write_failure(self):
        claim=self.ready()
        with self.assertRaisesRegex(IntakeError,"insufficient_space"):
            self.ingest(claim,Limits(claim.byte_count,2**63-1))
        def fail(fd,data):
            os.write(fd,data[:10])
            raise OSError(errno.ENOSPC,"disk full")
        with patch.object(intake,"_write_all",side_effect=fail):
            with self.assertRaisesRegex(IntakeError,"filesystem_failure"):
                self.ingest(claim)
        self.assertFalse(list((self.root/"sha256").iterdir()))
        self.assertFalse(list((self.root/"parts").iterdir()))
        self.assertFalse(self.ingest(claim).reused)

    def test_atomic_no_clobber_when_target_appears(self):
        claim=self.ready()
        target=self.root/"sha256"/claim.sha256
        real=os.link
        def race(*args,**kwargs):
            target.write_bytes(b"x"*claim.byte_count)
            target.chmod(0o600)
            return real(*args,**kwargs)
        with patch.object(intake.os,"link",side_effect=race):
            with self.assertRaisesRegex(IntakeError,"object_integrity_failure"):
                self.ingest(claim)
        self.assertEqual(target.read_bytes(),b"x"*claim.byte_count)
        self.assertFalse(list((self.root/"parts").iterdir()))

    def test_concurrent_publish_no_duplicate(self):
        claim=self.ready()
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(lambda _:self.ingest(claim),range(5)))
        self.assertEqual(sum(not r.reused for r in results),1)
        self.assertEqual(len(list((self.root/"sha256").iterdir())),1)

    def test_real_process_death_before_and_after_publication(self):
        claim=self.ready()
        code="""import os,sys
from pathlib import Path
from youtube_manager import intake
root=Path(sys.argv[1])
claim=intake.Completion(sys.argv[2],int(sys.argv[3]),sys.argv[4])
if sys.argv[5]=='before':
    real=intake._verify_named
    def die(*args,**kwargs):
        real(*args,**kwargs)
        os._exit(73)
    intake._verify_named=die
else:
    real=os.link
    def die(*args,**kwargs):
        real(*args,**kwargs)
        os._exit(74)
    os.link=die
intake.ingest_fixture(root,claim,intake.Limits(4000000,0))
"""
        args=[sys.executable,"-c",code,str(self.root),claim.ready_name,str(claim.byte_count),claim.sha256]
        result=subprocess.run(args+["before"],timeout=10,capture_output=True)
        self.assertEqual(result.returncode,73,result.stderr)
        report=scan_fixture_recovery(self.root,self.limits)
        self.assertEqual(report.temporary_count,1)
        self.assertEqual(report.object_digests,())
        result=subprocess.run(args+["after"],timeout=10,capture_output=True)
        self.assertEqual(result.returncode,74,result.stderr)
        report=scan_fixture_recovery(self.root,self.limits)
        self.assertEqual(report.temporary_count,2)
        self.assertEqual(report.object_digests,(claim.sha256,))
        self.assertTrue(self.ingest(claim).reused)
        self.assertTrue(verify_fixture_object(self.root,claim.sha256,claim.byte_count,self.limits))
        self.assertEqual(scan_fixture_recovery(self.root,self.limits).temporary_count,2)

    def test_failed_publication_fsync_retains_recoverable_part(self):
        claim=self.ready()
        real=os.fsync
        final_inode=(self.root/"sha256").stat().st_ino
        def fail(fd):
            if os.fstat(fd).st_ino==final_inode:
                raise OSError(errno.EIO,"injected directory sync failure")
            real(fd)
        with patch.object(intake.os,"fsync",side_effect=fail):
            with self.assertRaisesRegex(IntakeError,"filesystem_failure"):
                self.ingest(claim)
        self.assertEqual(scan_fixture_recovery(self.root,self.limits).temporary_count,1)
        self.assertTrue(self.ingest(claim).reused)

    def test_recovery_bounded_and_missing_object(self):
        claim=self.ready()
        with self.assertRaisesRegex(IntakeError,"object_missing"):
            verify_fixture_object(self.root,claim.sha256,claim.byte_count,self.limits)
        for i in range(4):
            (self.root/"parts"/("part-"+f"{i:032x}")).write_bytes(b"x")
        report=scan_fixture_recovery(self.root,Limits(100,0,2))
        self.assertTrue(report.truncated)
        self.assertEqual(report.temporary_count,2)
        self.assertEqual(len(list((self.root/"parts").iterdir())),4)

    def test_permissions_and_unsafe_marker(self):
        claim=self.ready()
        self.root.chmod(0o755)
        with self.assertRaisesRegex(IntakeError,"unsafe_directory"):
            self.ingest(claim)
        self.root.chmod(0o700)
        (self.root/"fixture.marker").write_bytes(b"invalid")
        with self.assertRaisesRegex(IntakeError,"invalid_fixture"):
            self.ingest(claim)


if __name__=="__main__":
    unittest.main()
