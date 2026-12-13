"""Chengdu: a private, one-job Unix channel between the CLI and OSS service users."""

import fcntl
import json
import logging
import os
import select
import socket
import stat
from contextlib import closing
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from app import CliSettings, Job, JobCancelled, JobRun, Settings, local_originals, quote_image

FLASH = "high_aes_general_v50_flash"
MAX_PACKET = 32 * 1024


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project: UUID
    submission: UUID
    count: int
    job: Job | None  # None means operator recovery, never a new generation.
    quote: bool = False


def serve_one(peer: socket.socket, config: CliSettings) -> None:
    def disconnected():
        return bool(select.select([peer], [], [], 0)[0]) and not peer.recv(1, socket.MSG_PEEK)

    peer.settimeout(5)
    request = Request.model_validate_json(peer.recv(MAX_PACKET + 1))
    if (str(request.project) != config.project or request.count not in (1, 2, 4)
            or (request.job is not None and request.job.n != request.count)):
        raise ValueError("Invalid CLI job")
    run = JobRun(config, disconnected=disconnected)
    peer.settimeout(30)
    if request.quote:
        if request.job is None:
            raise ValueError("Missing quote job")
        cost = quote_image(config, request.job, run)
        peer.sendall(str(cost).encode())
        return
    with closing(local_originals(config, str(request.submission), request.count, run, request.job)) as images:
        for index, (image, receipt, resource) in enumerate(images, 1):
            run.remaining()
            # The file is already unlinked. No user-supplied path or CLI argument list crosses the socket.
            meta = {k: receipt.get(k) for k in ("size", "sha256", "contentType")}
            meta.update(index=index, resourceId=resource)
            socket.send_fds(peer, [json.dumps(meta).encode()], [image.fileno()])
            image.close()
            if index < request.count and peer.recv(2) != b"+":
                raise JobCancelled()


def remote_quote(config: Settings, job: Job, run: JobRun) -> int:
    request = Request(project=UUID(config.project), submission=uuid4(), count=job.n, job=job, quote=True)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
        peer.settimeout(min(3, run.remaining()))
        peer.connect(config.cli_socket)
        peer.sendall(request.model_dump_json().encode())
        while not select.select([peer], [], [], min(0.1, run.remaining()))[0]:
            pass
        cost = peer.recv(MAX_PACKET)
        if not cost.isdigit() or len(cost) > 7 or int(cost) > 1_000_000:
            raise RuntimeError("Invalid quote response")
        return int(cost)


def remote_originals(config: Settings, submit_id: str, count: int, run: JobRun, job: Job | None):
    if config.model != FLASH or config.credit_ceiling != 0:
        raise ValueError("Unquoted default must be zero-credit Flash")
    request = Request(project=UUID(config.project), submission=UUID(submit_id), count=count, job=job)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
        peer.settimeout(min(3, run.remaining()))
        peer.connect(config.cli_socket)
        run.remaining()
        peer.sendall(request.model_dump_json().encode())
        seen = set()
        for index in range(1, count + 1):
            run.remaining()
            if index > 1:
                peer.sendall(b"+")
            while not select.select([peer], [], [], min(0.1, run.remaining()))[0]:
                pass
            raw, fds, flags, _ = socket.recv_fds(peer, MAX_PACKET, 1, getattr(socket, "MSG_CMSG_CLOEXEC", 0))
            try:
                if len(fds) != 1 or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
                    raise RuntimeError("CLI channel interrupted")
                info = os.fstat(fds[0])
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 0
                        or fcntl.fcntl(fds[0], fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY):
                    raise RuntimeError("Invalid CLI descriptor")
                receipt = json.loads(raw)
                resource = receipt["resourceId"]
                if (receipt["index"] != index or not isinstance(resource, str)
                        or not resource or resource in seen):
                    raise RuntimeError("Invalid CLI result sequence")
                seen.add(resource)
                with os.fdopen(fds[0], "rb", closefd=False) as image:
                    yield image, receipt, resource
            finally:
                for fd in fds:
                    os.close(fd)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if (os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1"
            or os.environ["DREAMINA_MODEL"] != FLASH or os.environ["DREAMINA_CREDIT_CEILING"] != "0"):
        raise RuntimeError("Require systemd socket activation and zero-credit Flash default")
    config = CliSettings(Path(os.environ["DREAMINA_CLI"]), os.environ["DREAMINA_PROFILE"],
                         str(UUID(os.environ["DREAMINA_PROJECT"])), FLASH)
    with socket.socket(fileno=3) as server:
        server.set_inheritable(False)
        while True:
            peer, _ = server.accept()
            with peer:
                try:
                    serve_one(peer, config)
                except Exception as exc:
                    logging.warning("CLI job stopped: %s", type(exc).__name__)


if __name__ == "__main__":
    main()
