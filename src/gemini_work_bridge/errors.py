"""Error hierarchy for the Gemini Bridge transport."""


class GeminiBridgeError(Exception):
    """Base class for all Gemini Bridge errors."""


class BridgeTransportError(GeminiBridgeError):
    """An ssh/rsync subprocess failed or its binary is missing."""


class PayloadTooLargeError(GeminiBridgeError):
    """The staged bundle meets or exceeds the size limit."""

    def __init__(self, message, size=None, limit=None):
        super().__init__(message)
        self.size = size
        self.limit = limit


class ContractError(GeminiBridgeError):
    """A job id, spec, or result violates the v1.0 wire contract."""


class JobNotFoundError(ContractError):
    """The job does not exist under the bridge root (design D3).

    A subclass of :class:`ContractError` so an existing ``except
    ContractError`` still catches it.
    """


class BundleCheckError(GeminiBridgeError):
    """A bundle failed one or more pre-upload checks (design D10).

    ``report`` is the :class:`~gemini_work_bridge.bundle_check.BundleCheckReport`
    that produced the failure. The message is built from the failed check
    names only, never from a finding's content, so it is safe to print.
    """

    def __init__(self, report):
        self.report = report
        failed = [name for name, status in report.checks.items() if status == "fail"]
        super().__init__(f"bundle check failed: {', '.join(failed)}")


class MissingOutputError(ContractError):
    """The result says ``ok`` but an expected output is absent after the pull.

    ``missing`` is the sorted list of the file names that were not found in
    the local fetch directory, so a caller can act on them without parsing the
    message.
    """

    def __init__(self, missing, job_id=None):
        self.missing = sorted(missing)
        self.job_id = job_id
        names = ", ".join(self.missing)
        location = f"job {job_id}: " if job_id is not None else ""
        super().__init__(f"{location}expected output(s) missing after fetch: {names}")


class WakeError(GeminiBridgeError):
    """The SMTP or Gmail wake ping could not be sent."""


class DriveAmbiguityError(GeminiBridgeError):
    """More than one non-trashed Drive item shares a name under a folder.

    Deliberately not a ``BridgeTransportError``: a sensor must fail at once
    on an ambiguous path instead of poking until its timeout.
    """

    def __init__(self, path, name, parent_id, ids):
        self.path = path
        self.name = name
        self.parent_id = parent_id
        self.ids = list(ids)
        super().__init__(
            f"Drive path '{path}': {len(self.ids)} items named '{name}' under "
            f"folder {parent_id} (ids: {', '.join(self.ids)}); "
            "remove or rename the duplicates"
        )
