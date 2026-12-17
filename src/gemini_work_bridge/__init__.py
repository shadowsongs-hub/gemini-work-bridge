"""Gemini Bridge: hand offline jobs to an LLM on the Gemini app quota."""

from gemini_work_bridge.bundle_check import (
    CHECK_NAMES,
    BundleCheckReport,
    check_bundle,
)
from gemini_work_bridge.client import GeminiBridgeClient, JobStatus, WorkerOccupancy
from gemini_work_bridge.config import BridgeConfig, SmtpConfig, resolve_remote_root
from gemini_work_bridge.contract import (
    SCHEMA_VERSION,
    ExpectedOutput,
    JobInput,
    JobResult,
    JobSpec,
    ResultArtifact,
    WorkerStatus,
    validate_job_id,
    wake_subject,
)
from gemini_work_bridge.drive import DriveConfig, DriveTransport, build_drive_client
from gemini_work_bridge.errors import (
    BridgeTransportError,
    BundleCheckError,
    ContractError,
    DriveAmbiguityError,
    GeminiBridgeError,
    JobNotFoundError,
    MissingOutputError,
    PayloadTooLargeError,
    WakeError,
)
from gemini_work_bridge.payload import (
    MAX_BUNDLE_BYTES,
    bundle_size,
    check_bundle_size,
    inputs_from_dir,
    write_csv,
    write_jsonl,
    write_sqlite,
)
from gemini_work_bridge.transport import SshTransport
from gemini_work_bridge.wake import GmailWake, send_wake

__all__ = [
    "SCHEMA_VERSION",
    "MAX_BUNDLE_BYTES",
    "CHECK_NAMES",
    "BridgeConfig",
    "BridgeTransportError",
    "BundleCheckError",
    "BundleCheckReport",
    "ContractError",
    "DriveAmbiguityError",
    "DriveConfig",
    "DriveTransport",
    "ExpectedOutput",
    "GeminiBridgeClient",
    "GeminiBridgeError",
    "GmailWake",
    "JobInput",
    "JobNotFoundError",
    "JobResult",
    "JobSpec",
    "JobStatus",
    "MissingOutputError",
    "PayloadTooLargeError",
    "ResultArtifact",
    "SmtpConfig",
    "SshTransport",
    "WakeError",
    "WorkerOccupancy",
    "WorkerStatus",
    "build_drive_client",
    "bundle_size",
    "check_bundle",
    "check_bundle_size",
    "inputs_from_dir",
    "resolve_remote_root",
    "send_wake",
    "validate_job_id",
    "wake_subject",
    "write_csv",
    "write_jsonl",
    "write_sqlite",
]
