import errno
import os
import socket
import time
import uuid

LOCK_WAIT_TIMEOUT_SECONDS = 30
LOCK_RETRY_DELAY_SECONDS = 0.05
LOCK_MAX_RETRY_DELAY_SECONDS = 0.5
_atomic_lock_owners = {}


def _atomic_create_flock(file_descriptor, operation, lock_path):
    active_path = f"{os.fspath(lock_path)}.exclusive"
    owner_key = (os.getpid(), file_descriptor)

    if operation & LOCK_UN:
        owner = _atomic_lock_owners.get(owner_key)
        if owner is None:
            return
        owner_path, owner_token = owner
        try:
            with open(owner_path, "r", encoding="utf-8") as file:
                current_owner = file.read()
        except FileNotFoundError:
            del _atomic_lock_owners[owner_key]
            return
        if current_owner != owner_token:
            raise RuntimeError(
                f"Fossa database lock ownership changed: {owner_path}"
            )
        os.unlink(owner_path)
        del _atomic_lock_owners[owner_key]
        return

    if owner_key in _atomic_lock_owners:
        return

    deadline = time.monotonic() + LOCK_WAIT_TIMEOUT_SECONDS
    retry_delay = LOCK_RETRY_DELAY_SECONDS
    while True:
        try:
            marker_fd = os.open(
                active_path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
        except FileExistsError as error:
            if operation & LOCK_NB:
                raise BlockingIOError(
                    errno.EACCES, "file is locked"
                ) from error
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BlockingIOError(
                    errno.EAGAIN,
                    f"Timed out waiting for Fossa database lock: {active_path}",
                ) from error
            time.sleep(min(retry_delay, remaining))
            retry_delay = min(
                retry_delay * 2,
                LOCK_MAX_RETRY_DELAY_SECONDS,
            )
            continue

        owner_token = (
            f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}\n"
        )
        owner_bytes = owner_token.encode("utf-8")
        try:
            if os.write(marker_fd, owner_bytes) != len(owner_bytes):
                raise OSError(errno.EIO, "short write for Fossa database lock")
        except OSError:
            os.close(marker_fd)
            os.unlink(active_path)
            raise
        os.close(marker_fd)
        _atomic_lock_owners[owner_key] = (active_path, owner_token)
        return


if os.name == "nt":
    import msvcrt

    LOCK_SH = 1
    LOCK_EX = 2
    LOCK_NB = 4
    LOCK_UN = 8

    def flock(file_descriptor, operation, lock_path=None):
        if lock_path is not None:
            return _atomic_create_flock(
                file_descriptor,
                operation,
                lock_path,
            )

        os.lseek(file_descriptor, 0, os.SEEK_SET)

        if operation & LOCK_UN:
            msvcrt.locking(file_descriptor, msvcrt.LK_UNLCK, 1)
            return

        if operation & LOCK_NB:
            try:
                msvcrt.locking(file_descriptor, msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise BlockingIOError(
                    errno.EACCES, "file is locked"
                ) from error
            return

        while True:
            try:
                msvcrt.locking(file_descriptor, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                time.sleep(0.05)
else:
    import fcntl

    LOCK_SH = fcntl.LOCK_SH
    LOCK_EX = fcntl.LOCK_EX
    LOCK_NB = fcntl.LOCK_NB
    LOCK_UN = fcntl.LOCK_UN

    def flock(file_descriptor, operation, lock_path=None):
        if lock_path is not None:
            return _atomic_create_flock(
                file_descriptor,
                operation,
                lock_path,
            )

        deadline = time.monotonic() + LOCK_WAIT_TIMEOUT_SECONDS
        retry_delay = LOCK_RETRY_DELAY_SECONDS
        io_error_attempts = 0
        contention_errors = {errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK}

        while True:
            try:
                fcntl.flock(file_descriptor, operation)
                return
            except OSError as error:
                if error.errno in contention_errors:
                    if operation & LOCK_NB:
                        raise BlockingIOError(
                            errno.EACCES, "file is locked"
                        ) from error
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise
                    time.sleep(min(retry_delay, remaining))
                    retry_delay = min(
                        retry_delay * 2,
                        LOCK_MAX_RETRY_DELAY_SECONDS,
                    )
                    continue

                if error.errno != errno.EIO or io_error_attempts >= 4:
                    raise

                io_error_attempts += 1
                time.sleep(io_error_attempts * LOCK_RETRY_DELAY_SECONDS)
