"""SSH/rsync transport over the system binaries.

Argument lists only -- never ``shell=True`` locally. Remote commands are
joined with ``shlex.join`` and sent as one ssh argument. rsync uses only
``-a`` and ``-e`` so the old macOS rsync 2.6.9 / openrsync keeps working;
folders are created with ``ssh mkdir -p`` first.
"""

import shlex
import subprocess

from gemini_work_bridge.errors import BridgeTransportError


class SshTransport:
    def __init__(self, config, ssh_binary="ssh", rsync_binary="rsync"):
        self.config = config
        self.ssh_binary = ssh_binary
        self.rsync_binary = rsync_binary

    @property
    def _target(self):
        return f"{self.config.user}@{self.config.host}"

    def _ssh_options(self):
        opts = [
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={self.config.connect_timeout}",
        ]
        if self.config.port:
            opts += ["-p", str(self.config.port)]
        if self.config.key_file:
            opts += ["-i", str(self.config.key_file)]
        if self.config.strict_host_key_checking:
            opts += [
                "-o",
                f"StrictHostKeyChecking={self.config.strict_host_key_checking}",
            ]
        if self.config.known_hosts_file:
            opts += ["-o", f"UserKnownHostsFile={self.config.known_hosts_file}"]
        return opts

    def _execute(self, argv):
        binary = argv[0]
        try:
            completed = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=self.config.command_timeout,
            )
        except FileNotFoundError as exc:
            raise BridgeTransportError(
                f"{binary} binary not found ({binary!r}): install ssh/rsync "
                f"in the worker image ({exc})"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise BridgeTransportError(
                f"{binary} timed out after {self.config.command_timeout}s: {exc}"
            ) from exc
        if completed.returncode == 255:
            raise BridgeTransportError(
                f"{binary} transport failed (exit 255): {completed.stderr.strip()}"
            )
        return completed

    def _check(self, completed, argv0):
        if completed.returncode != 0:
            raise BridgeTransportError(
                f"{argv0} failed (exit {completed.returncode}): "
                f"{completed.stderr.strip()}"
            )
        return completed

    def run(self, remote_cmd):
        """Run a remote command given as a list; sent via shlex.join."""
        argv = [
            self.ssh_binary,
            *self._ssh_options(),
            self._target,
            shlex.join(remote_cmd),
        ]
        return self._check(self._execute(argv), self.ssh_binary)

    def mkdir_p(self, path):
        return self.run(["mkdir", "-p", path])

    def read_text(self, path):
        """Return file text, or None when the file is missing (exit 1)."""
        argv = [
            self.ssh_binary,
            *self._ssh_options(),
            self._target,
            f"test -f {shlex.quote(path)} && cat {shlex.quote(path)}",
        ]
        completed = self._execute(argv)
        if completed.returncode == 0:
            return completed.stdout
        if completed.returncode == 1:
            return None
        raise BridgeTransportError(
            f"ssh read_text failed (exit {completed.returncode}): "
            f"{completed.stderr.strip()}"
        )

    def exists(self, path):
        """Return True/False for a remote path; other exits are errors."""
        argv = [
            self.ssh_binary,
            *self._ssh_options(),
            self._target,
            f"test -e {shlex.quote(path)}",
        ]
        completed = self._execute(argv)
        if completed.returncode == 0:
            return True
        if completed.returncode == 1:
            return False
        raise BridgeTransportError(
            f"ssh exists failed (exit {completed.returncode}): "
            f"{completed.stderr.strip()}"
        )

    def _rsync(self, local, remote_spec):
        # -e takes one string: "ssh <opts...>" (port becomes -p inside it)
        ssh_e = " ".join([self.ssh_binary, *self._ssh_options()])
        argv = [self.rsync_binary, "-a", "-e", ssh_e, local, remote_spec]
        return self._check(self._execute(argv), self.rsync_binary)

    def push(self, local, remote):
        return self._rsync(str(local), f"{self._target}:{shlex.quote(remote)}")

    def pull(self, remote, local):
        return self._rsync(f"{self._target}:{shlex.quote(remote)}", str(local))

    def move(self, src, dst):
        return self.run(["mv", src, dst])

    def remove_tree(self, path):
        return self.run(["rm", "-rf", path])

    def gc(self, root, older_than_days):
        return self.run(
            [
                "find",
                f"{root}/inbox",
                f"{root}/outbox",
                "-mindepth",
                "1",
                "-maxdepth",
                "1",
                "-type",
                "d",
                "-mtime",
                f"+{int(older_than_days)}",
                "-exec",
                "rm",
                "-rf",
                "{}",
                "+",
            ]
        )
