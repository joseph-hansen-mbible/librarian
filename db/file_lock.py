import errno
import os
import time


if os.name == "nt":
    import msvcrt

    LOCK_SH = 1
    LOCK_EX = 2
    LOCK_NB = 4
    LOCK_UN = 8

    def flock(file_descriptor, operation):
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
    LOCK_WAIT_TIMEOUT_SECONDS = 30
    LOCK_RETRY_DELAY_SECONDS = 0.05
    LOCK_MAX_RETRY_DELAY_SECONDS = 0.5

    def flock(file_descriptor, operation):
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
