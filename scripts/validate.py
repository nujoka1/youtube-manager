"""Standard-library offline validation gate; optional package checks need pip."""
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MIN_TESTS = 329
REQUIRED_TRANSCRIPTION_TESTS = {
    "test_action_binding",
    "test_original_timeline_binding",
    "test_json_integer_overflow",
    "test_json_integer_boundary",
    "test_valid_and_stable",
    "test_recording_binding",
    "test_request_invalid_fields",
    "test_wrong_request",
    "test_unknown_field",
    "test_duplicate_key",
    "test_invalid_json",
    "test_payload_limit",
    "test_coverage_gap",
    "test_coverage_overlap",
    "test_incomplete_coverage",
    "test_missing_speech",
    "test_boolean_timestamp",
    "test_segment_outside_speech",
    "test_word_overlap",
    "test_word_text_mismatch",
    "test_invalid_score",
    "test_score_range_bound_to_request",
    "test_invalid_score_range",
    "test_unsupported_language",
    "test_invalid_unicode",
    "test_no_speech",
    "test_uncertainty_not_silence",
    "test_inert_instruction_text",
}
REQUIRED_LOCAL_ASR_TESTS = {
    "test_candidate_is_inert_and_stable",
    "test_empty_is_uncertain_not_silence",
    "test_failure_cannot_carry_transcript",
    "test_failure_outcomes_are_inert",
    "test_fake_engine_result",
    "test_identity_binding",
    "test_invalid_failure",
    "test_invalid_request",
    "test_invalid_unicode",
    "test_malformed_bytes",
    "test_overlap",
    "test_source_mutation",
    "test_timing_bounds",
    "test_unknown_fields",
    "test_unsupported_language",
    "test_wrong_request",
}
REQUIRED_MODEL_TESTS = {
    "test_committed_lock_and_probe",
    "test_committed_manifest",
    "test_corrupt_same_size",
    "test_duplicate_json_key",
    "test_duplicate_or_traversal_file",
    "test_extra_file",
    "test_fifo_file",
    "test_hardlink_file",
    "test_invalid_identity",
    "test_invalid_size",
    "test_missing_file",
    "test_symlink_directory",
    "test_symlink_file",
    "test_valid_evidence_inert",
    "test_wrong_anchor",
    "test_wrong_size",
}
REQUIRED_SMOKE_TESTS = {
    "test_bounded_success",
    "test_child_failure",
    "test_duplicate_keys_denied",
    "test_out_of_bounds_timing",
    "test_output_limit",
    "test_result_inert",
    "test_result_promotion_denied",
    "test_timeout",
    "test_untrusted_input_denied",
}
REQUIRED_MEDIA_PILOT_TESTS = {
    "test_admission_inert",
    "test_probe_ambiguous_audio",
    "test_probe_invalid_origin",
    "test_probe_missing_audio",
    "test_probe_single_audio",
    "test_result_bound",
    "test_result_no_execution_authority",
    "test_result_wrong_binding",
    "test_result_wrong_timing",
    "test_source_oversize",
    "test_source_sealed_immutable",
    "test_source_size_mismatch",
    "test_source_symlink",
    "test_source_wrong_hash",
}
REQUIRED_LONG_MEDIA_TESTS = {
    "test_child_diagnostic_filters_untrusted_content",
    "test_child_signal",
    "test_chunk_tail",
    "test_cross_chunk_timestamp",
    "test_decode_only_bound",
    "test_duration_limit",
    "test_duration_truncation",
    "test_exact_boundary",
    "test_full_authority_inert",
    "test_missing_chunk",
    "test_probe_binding",
    "test_safe_child_diagnostic",
    "test_srt_absolute_time",
    "test_srt_empty_is_not_silence_evidence",
    "test_supervisor_propagates_only_sanitized_failure",
    "test_wrong_chunk_offset",
    "test_wrong_source_binding",
}
REQUIRED_CHECKPOINT_TESTS = {
    "test_bad_timestamp_denied",
    "test_malformed_checkpoint_denied",
    "test_missing_then_restart",
    "test_no_overwrite",
    "test_symlink_file_denied",
    "test_world_readable_directory_denied",
    "test_wrong_audio",
    "test_wrong_pcm",
    "test_wrong_request",
}
FORBIDDEN_IMPORTS = {
    "socket", "ssl", "http", "urllib", "ftplib", "smtplib", "telnetlib",
    "subprocess", "ctypes", "pickle", "marshal", "importlib", "webbrowser",
    "multiprocessing",
}
FORBIDDEN_OS = {"system", "popen", "fork", "forkpty", "posix_spawn", "posix_spawnp", "startfile"}
FORBIDDEN_BUILTINS = {"eval", "exec", "__import__"}
_SECRET_MARKERS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{35}\b"),
    re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{24,}\b"),
)


class ValidationFailure(RuntimeError):
    pass


def inspect_source(path: Path) -> list[str]:
    """Narrow AST and hygiene checks; not a sandbox or comprehensive scanner."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    errors = []
    if any(pattern.search(source) for pattern in _SECRET_MARKERS):
        errors.append("possible embedded credential marker (value withheld)")
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                aliases[item.asname or item.name.split(".")[0]] = item.name
                root = item.name.split(".")[0]
                if root in FORBIDDEN_IMPORTS or root not in sys.stdlib_module_names | {"youtube_manager"}:
                    errors.append(f"line {node.lineno}: disallowed import")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            module = node.module or ""
            root = module.split(".")[0]
            if root in FORBIDDEN_IMPORTS or root not in sys.stdlib_module_names | {"youtube_manager"}:
                errors.append(f"line {node.lineno}: disallowed import")
            for item in node.names:
                aliases[item.asname or item.name] = module + "." + item.name
                if item.name == "*":
                    errors.append(f"line {node.lineno}: wildcard import")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        if isinstance(target, ast.Name):
            qualified = aliases.get(target.id, target.id)
        elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
            qualified = aliases.get(target.value.id, target.value.id) + "." + target.attr
        else:
            continue
        if (qualified in FORBIDDEN_BUILTINS or qualified.removeprefix("builtins.") in FORBIDDEN_BUILTINS
                or qualified.startswith("os.") and
                (qualified[3:] in FORBIDDEN_OS or qualified[3:].startswith(("exec", "spawn")))):
            errors.append(f"line {node.lineno}: disallowed execution primitive")
    if not source.endswith("\n") or any(line != line.rstrip() for line in source.splitlines()):
        errors.append("missing final newline or trailing whitespace")
    # Compile without creating bytecode or importing the module.
    compile(tree, str(path), "exec")
    return errors


def static_gate() -> dict:
    paths = sorted((ROOT / "src").rglob("*.py"))
    issues = []
    for path in paths:
        issues.extend(f"{path.relative_to(ROOT)}: {issue}" for issue in inspect_source(path))
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    if config["project"].get("dependencies") != []:
        issues.append("runtime dependencies changed; review offline policy")
    if config["project"].get("scripts", {}).get("youtube-manager") != "youtube_manager.cli:main":
        issues.append("unexpected console entry point")
    if issues:
        raise ValidationFailure("; ".join(issues))
    return {"source_modules_checked": len(paths), "runtime_dependencies": 0,
            "credential_marker_check": "passed"}


def run(command, *, cwd=ROOT, env=None, timeout=180) -> str:
    result = subprocess.run(command, cwd=cwd, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    if result.returncode:
        # Do not include raw subprocess output in durable evidence. Local console
        # output helps debugging and contains only synthetic test/build inputs.
        print(result.stdout[-12000:], file=sys.stderr)
        raise ValidationFailure(f"subprocess failed ({result.returncode})")
    return result.stdout


REQUIRED_TRANSCRIPT_STORE_TESTS = frozenset(["test_register_and_replay","test_conflict_preserves_original","test_wrong_source_denied","test_invalid_payload_denied","test_stop_denies_replay","test_revocation_denies_registration","test_audit_failure_rolls_back_candidate","test_read_verified","test_read_missing","test_read_stop","test_read_revocation","test_read_wrong_binding","test_read_audit_failure_withholds_bytes","test_corrupt_row_verifier","test_concurrent_identical_registration","test_concurrent_conflicting_registration","test_cross_process_registration_contention","test_corrupt_storage_denies_read_and_replay","test_read_commit_failure_withholds_bytes","test_process_termination_registration","test_clock_high_water_survives_registration_audit_failure","test_clock_high_water_survives_retrieval_audit_failure","test_full_transaction_failure_loses_clock_observation","test_pending_intent_blocks_all_decision_paths","test_active_rights_intent_blocks_competing_transcript"])


def check_required_transcript_store_tests(output):
    passed = set(re.findall(r"^(test_\w+) \(test_transcript_store\.TranscriptStoreTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not REQUIRED_TRANSCRIPT_STORE_TESTS <= passed:
        missing = sorted(REQUIRED_TRANSCRIPT_STORE_TESTS - passed)
        lines = output.splitlines()
        for index, line in enumerate(lines):
            if any(name in line for name in missing):
                for nearby in lines[max(0, index-1):index+8]:
                    print("mandatory-test diagnostic:", repr(nearby[:500]), file=sys.stderr)
        raise ValidationFailure("required transcript store tests missing or unsuccessful: " + ", ".join(missing))
    return len(REQUIRED_TRANSCRIPT_STORE_TESTS)


def test_gate() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    output = run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], env=env)
    summary = parse_test_summary(output)
    summary["required_transcription_tests"] = check_required_transcription_tests(output)
    summary["required_transcript_schema_tests"] = check_required_transcript_schema_tests(output)
    summary["required_transcript_store_tests"] = check_required_transcript_store_tests(output)
    summary["required_clock_guard_tests"] = check_required_clock_guard_tests(output)
    summary["required_clock_schema_tests"] = check_required_clock_schema_tests(output)
    summary["required_local_asr_tests"] = check_required_local_asr_tests(output)
    summary["required_model_integrity_tests"] = check_required_model_tests(output)
    summary["required_synthetic_smoke_tests"] = check_required_smoke_tests(output)
    summary["required_media_pilot_tests"] = check_required_media_pilot_tests(output)
    summary["required_long_media_tests"] = check_required_long_media_tests(output)
    summary["required_checkpoint_tests"] = check_required_checkpoint_tests(output)
    return summary


def check_required_checkpoint_tests(output):
    passed = set(re.findall(
        r"^(test_\w+) \(test_checkpoints\.CheckpointTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not REQUIRED_CHECKPOINT_TESTS <= passed:
        raise ValidationFailure("required checkpoint tests missing or unsuccessful")
    return len(REQUIRED_CHECKPOINT_TESTS)


def check_required_long_media_tests(output):
    passed = set(re.findall(
        r"^(test_\w+) \(test_long_media_pilot\.LongMediaPilotTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not REQUIRED_LONG_MEDIA_TESTS <= passed:
        raise ValidationFailure("required long media tests missing or unsuccessful")
    return len(REQUIRED_LONG_MEDIA_TESTS)


def check_required_media_pilot_tests(output):
    passed = set(re.findall(
        r"^(test_\w+) \(test_media_pilot\.MediaPilotTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not REQUIRED_MEDIA_PILOT_TESTS <= passed:
        raise ValidationFailure("required media pilot tests missing or unsuccessful")
    return len(REQUIRED_MEDIA_PILOT_TESTS)


def check_required_smoke_tests(output):
    passed = set(re.findall(
        r"^(test_\w+) \(test_synthetic_smoke\.SyntheticSmokeTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not REQUIRED_SMOKE_TESTS <= passed:
        raise ValidationFailure("required synthetic smoke tests missing or unsuccessful")
    return len(REQUIRED_SMOKE_TESTS)


def check_required_model_tests(output):
    passed = set(re.findall(
        r"^(test_\w+) \(test_model_integrity\.ModelIntegrityTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not REQUIRED_MODEL_TESTS <= passed:
        raise ValidationFailure("required model integrity tests missing or unsuccessful")
    return len(REQUIRED_MODEL_TESTS)


def check_required_local_asr_tests(output):
    passed = set(re.findall(
        r"^(test_\w+) \(test_local_asr_contract\.LocalASRContractTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not REQUIRED_LOCAL_ASR_TESTS <= passed:
        raise ValidationFailure("required local ASR tests missing or unsuccessful")
    return len(REQUIRED_LOCAL_ASR_TESTS)


def check_required_clock_schema_tests(output):
    required = {"test_pending_intent_survives_reopen_and_blocks_second_insert",
                "test_v9_upgrade_failure_rolls_back_and_retry_succeeds",
                "test_missing_guard_rejected",
                "test_replace_cannot_overwrite_pending_intent",
                "test_missing_replacement_guard_rejected"}
    passed = set(re.findall(r"^(test_\w+) \(test_clock_schema\.ClockSchemaTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not required <= passed:
        raise ValidationFailure("required clock schema tests missing or unsuccessful")
    return len(required)


def check_required_clock_guard_tests(output):
    required = {"test_success_clears_intent", "test_first_commit_failure_never_enters_decision",
                "test_failed_decision_blocks_reopen",
                "test_competing_connection_cannot_take_pending_intent",
                "test_pending_intent_survives_backup_restore"}
    passed = set(re.findall(r"^(test_\w+) \(test_clock_guard\.ClockGuardTests\.\1\) \.\.\. ok$", output, re.MULTILINE))
    if not required <= passed:
        raise ValidationFailure("required clock guard tests missing or unsuccessful")
    return len(required)


def check_required_transcription_tests(output: str) -> int:
    passed = set(re.findall(
        r"^(test_\w+) \(test_transcription\.TranscriptionTests\.\1\) \.\.\. ok$",
        output, re.MULTILINE))
    if not REQUIRED_TRANSCRIPTION_TESTS <= passed:
        raise ValidationFailure("required transcription tests missing or not passed")
    return len(REQUIRED_TRANSCRIPTION_TESTS)


def check_required_transcript_schema_tests(output: str) -> int:
    required = {
        "test_upgrade_preserves_stop_and_history",
        "test_upgrade_rolls_back",
        "test_populated_v8_upgrade_preserves_all_existing_rows",
        "test_missing_trigger_rejected",
        "test_unbound_insert_rejected",
        "test_bound_row_immutable",
        "test_stop_blocks_bound_insert",
        "test_audit_immutable",
        "test_accepted_audit_operation_binding",
        "test_accepted_audit_wrong_admission_rejected",
        "test_missing_audit_binding_guard_rejected",
    }
    passed = set(re.findall(
        r"^(test_\w+) \(test_transcript_schema\.TranscriptSchemaTests\.\1\) \.\.\. ok$",
        output, re.MULTILINE))
    if not required <= passed:
        raise ValidationFailure("required transcript schema tests missing or not passed")
    return len(required)


def parse_test_summary(output: str) -> dict:
    match = re.search(r"^Ran (\d+) tests? in ", output, re.MULTILINE)
    if not match or int(match.group(1)) < MIN_TESTS or not output.strip().endswith("\nOK"):
        raise ValidationFailure("regression count/summary did not meet the gate")
    return {"tests_passed": int(match.group(1)), "minimum_tests": MIN_TESTS}


def package_gate() -> dict:
    pins = {}
    for line in (ROOT / "requirements-ci.txt").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            name, version = line.split("==")
            pins[name] = version
    actual = {name: importlib.metadata.version(name) for name in pins}
    if actual != pins:
        raise ValidationFailure("build tooling versions differ from requirements-ci.txt")
    with tempfile.TemporaryDirectory(prefix="ytm-validation-") as directory:
        sandbox = Path(directory)
        source = sandbox / "source"
        source.mkdir()
        shutil.copy2(ROOT / "pyproject.toml", source)
        shutil.copytree(ROOT / "src", source / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"))
        wheels = sandbox / "wheels"
        # Build and install entirely offline after provisioning pinned tools.
        run([sys.executable, "-m", "pip", "wheel", "--no-index", "--no-deps",
             "--no-build-isolation", "--wheel-dir", str(wheels), str(source)], cwd=sandbox)
        candidates = list(wheels.glob("*.whl"))
        if len(candidates) != 1:
            raise ValidationFailure("expected exactly one wheel")
        wheel = candidates[0]
        with zipfile.ZipFile(wheel) as archive:
            members = archive.namelist()
            expected = {str(path.relative_to(source / "src"))
                        for path in (source / "src/youtube_manager").rglob("*.py")}
            package = {name for name in members if name.startswith("youtube_manager/")}
            if package != expected or any(not (name in expected or ".dist-info/" in name)
                                           for name in members):
                raise ValidationFailure("wheel contents differ from the expected package")
        venv = sandbox / "venv"
        run([sys.executable, "-m", "venv", str(venv)], cwd=sandbox)
        python = venv / "bin/python"
        console = venv / "bin/youtube-manager"
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)], cwd=sandbox, env=env)
        run([str(python), "-m", "pip", "check"], cwd=sandbox, env=env)
        dependencies = json.loads(run([str(python), "-I", "-c",
            "import importlib.metadata as m,json; print(json.dumps(m.requires('youtube-manager') or []))"],
            cwd=sandbox, env=env))
        if dependencies:
            raise ValidationFailure("installed package has unexpected runtime dependencies")
        db = sandbox / "smoke.sqlite"
        def invoke(command, *opts):
            return json.loads(run([str(console), command, *opts], cwd=sandbox, env=env))
        for output in (invoke("status"), invoke("init-db", "--db", str(db)),
                       invoke("diagnostics", "--db", str(db)),
                       invoke("emergency-stop", "--db", str(db))):
            if output["mode"] != "OFF" or output["publishing_enabled"] or output["paid_calls_enabled"]:
                raise ValidationFailure("installed CLI violated offline defaults")
        if not invoke("status", "--db", str(db))["emergency_stop"]:
            raise ValidationFailure("installed CLI stop did not persist")
        if [row["action"] for row in invoke("governance-events", "--db", str(db))] != ["INITIALIZED", "EMERGENCY_STOP"]:
            raise ValidationFailure("installed CLI governance history invalid")
        return {"build_tools": actual, "wheel_name": wheel.name,
                "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                "clean_venv_install": True, "pip_check": "passed", "offline_cli_smoke": "passed"}


def source_digest() -> str:
    files = [ROOT / "pyproject.toml", ROOT / "requirements-ci.txt", ROOT / ".github/workflows/validate.yml"]
    for directory in ("src", "tests", "scripts"):
        files.extend((ROOT / directory).rglob("*.py"))
    files.extend(ROOT / name for name in ("asr/requirements-linux-x86_64-cp312.lock",
                                          "asr/model-manifest.json", "asr/probe.py", "asr/synthetic_smoke.py", "asr/media_pilot.py",
                                          "asr/long_media_pilot.py", "asr/checkpoints.py"))
    hasher = hashlib.sha256()
    for path in sorted(set(files)):
        hasher.update(str(path.relative_to(ROOT)).encode() + b"\0")
        hasher.update(hashlib.sha256(path.read_bytes()).digest())
    return hasher.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "output/validation-report.json")
    parser.add_argument("--source-only", action="store_true", help="Omit packaging; partial evidence only")
    args = parser.parse_args()
    report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
              "platform": platform.platform(), "source_sha256": source_digest(),
              "scope": "source_only" if args.source_only else "full_offline",
              "steps": {}, "result": "failed"}
    # CI_GIT_SHA is not assumed to represent this workspace; use GITHUB_SHA
    # only as reported CI metadata, alongside the actual input digest.
    revision = os.environ.get("GITHUB_SHA")
    if revision and re.fullmatch("[0-9a-f]{40}", revision):
        report["ci_reported_revision"] = revision
    checks = [("static_policy", static_gate), ("regression", test_gate)]
    if not args.source_only:
        checks.append(("package", package_gate))
    else:
        report["steps"]["package"] = {"status": "not_run"}
    for name, action in checks:
        start = time.monotonic()
        try:
            detail = action()
            report["steps"][name] = {"status": "passed", **detail}
        except Exception as exc:
            report["steps"][name] = {"status": "failed", "error_type": type(exc).__name__}
            if isinstance(exc, ValidationFailure):
                print(str(exc), file=sys.stderr)
        report["steps"][name]["seconds"] = round(time.monotonic()-start, 3)
    if all(report["steps"][name]["status"] == "passed" for name, _ in checks):
        report["result"] = "partial_pass" if args.source_only else "passed"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["result"] in ("passed", "partial_pass") else 1


if __name__ == "__main__":
    raise SystemExit(main())

