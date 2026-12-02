import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from contextlib import closing
from uuid import uuid4


def fossa_app_data_path():
    if sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "Fossa"
    elif os.name == "nt":
        data_root = os.environ.get("LOCALAPPDATA")
        path = Path(data_root) if data_root else Path.home() / "AppData" / "Local"
        path = path / "Joseph Hansen" / "Fossa"
    else:
        data_root = os.environ.get("XDG_DATA_HOME")
        path = (
            Path(data_root)
            if data_root
            else Path.home() / ".local" / "share"
        )
        path = path / "Fossa"
    return path


class LocalMetadataBridge:
    """Durable local-only queue between Fossa and Blender startup scripts."""

    def __init__(self, database_path=None):
        self.database_path = (
            Path(database_path)
            if database_path is not None
            else fossa_app_data_path() / "metadata-bridge.sqlite3"
        )
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        database_existed = self.database_path.exists()
        with closing(self._connect()) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    retry_offline INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    response_json TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at REAL NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            # TODO: Add retention cleanup for completed and failed Blender commands.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS blender_commands (
                    command_id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    response_json TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
        if not database_existed and os.name != "nt":
            self.database_path.chmod(0o600)

    def _connect(self):
        connection = sqlite3.connect(
            self.database_path,
            timeout=5,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    @staticmethod
    def _encode(value):
        try:
            return json.dumps(value, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError) as error:
            raise ValueError(f"Bridge message must be JSON serializable: {error}") from error

    def enqueue(self, action, payload, request_id=None, retry_offline=False):
        action = str(action).strip()
        if not action:
            raise ValueError("Bridge action must not be empty")
        if not isinstance(payload, dict):
            raise ValueError("Bridge payload must be a JSON object")
        if not isinstance(retry_offline, bool):
            raise ValueError("retry_offline must be a boolean")
        request_id = str(request_id or uuid4().hex).strip()
        if not request_id or any(ord(char) < 32 for char in request_id):
            raise ValueError("Bridge request ID must be a non-empty single line")
        payload_json = self._encode(payload)
        now = time.time()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT action, payload_json, retry_offline FROM requests "
                "WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["action"] != action
                    or existing["payload_json"] != payload_json
                    or bool(existing["retry_offline"]) != retry_offline
                ):
                    connection.rollback()
                    raise ValueError(
                        f"Bridge request ID {request_id!r} was reused with different data"
                    )
                connection.commit()
                return request_id
            connection.execute(
                """
                INSERT INTO requests (
                    request_id, action, payload_json, retry_offline,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'queued', ?, ?)
                """,
                (
                    request_id,
                    action,
                    payload_json,
                    int(retry_offline),
                    now,
                    now,
                ),
            )
            connection.commit()
        return request_id

    def claim_next(self):
        now = time.time()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM requests
                WHERE status = 'queued' AND next_attempt_at <= ?
                ORDER BY created_at, request_id
                LIMIT 1
                """,
                (now,),
            ).fetchone()
            if row is None:
                connection.commit()
                return None
            connection.execute(
                """
                UPDATE requests
                SET status = 'processing', attempts = attempts + 1, updated_at = ?
                WHERE request_id = ? AND status = 'queued'
                """,
                (now, row["request_id"]),
            )
            connection.commit()
        request = dict(row)
        request["payload"] = json.loads(request.pop("payload_json"))
        request["retry_offline"] = bool(request["retry_offline"])
        request["attempts"] += 1
        return request

    def complete(self, request_id, result):
        return self._finish(request_id, "completed", {"result": result})

    def fail(self, request_id, error, *, details=None):
        response = {"error": str(error)}
        if details is not None:
            if not isinstance(details, dict):
                raise ValueError("Bridge failure details must be an object")
            response.update(details)
        return self._finish(
            request_id,
            "failed",
            response,
        )

    def defer(self, request_id, error):
        now = time.time()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT attempts, retry_offline FROM requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if row is None or not row["retry_offline"]:
                connection.rollback()
                return False
            delay = min(60, 2 ** min(row["attempts"], 6))
            response_json = self._encode(
                {
                    "status": "unsynced",
                    "error": str(error),
                    "retry_in_seconds": delay,
                }
            )
            connection.execute(
                """
                UPDATE requests
                SET status = 'queued', response_json = ?,
                    next_attempt_at = ?, updated_at = ?
                WHERE request_id = ?
                """,
                (response_json, now + delay, now, request_id),
            )
            connection.commit()
        return True

    def _finish(self, request_id, status, response):
        response_json = self._encode(
            {
                "status": status,
                **response,
            }
        )
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                """
                UPDATE requests
                SET status = ?, response_json = ?, updated_at = ?
                WHERE request_id = ? AND status = 'processing'
                """,
                (status, response_json, time.time(), request_id),
            )
            return cursor.rowcount == 1

    def get(self, request_id):
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM requests WHERE request_id = ?",
                (str(request_id),),
            ).fetchone()
        if row is None:
            return None
        request = dict(row)
        request["payload"] = json.loads(request.pop("payload_json"))
        request["retry_offline"] = bool(request["retry_offline"])
        request["response"] = (
            json.loads(request.pop("response_json"))
            if request["response_json"] is not None
            else None
        )
        return request

    def requests_for_artist(self, artist):
        requests = []
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT * FROM requests
                WHERE status IN ('queued', 'processing', 'completed', 'failed')
                ORDER BY created_at, request_id
                """
            ).fetchall()
        for row in rows:
            request = dict(row)
            request["payload"] = json.loads(request.pop("payload_json"))
            request["retry_offline"] = bool(request["retry_offline"])
            request["response"] = (
                json.loads(request.pop("response_json"))
                if request["response_json"] is not None
                else None
            )
            if request["payload"].get("artist") == artist:
                requests.append(request)
        return requests

    def acknowledge(self, request_id):
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                "DELETE FROM requests WHERE request_id = ? "
                "AND status IN ('completed', 'failed')",
                (str(request_id),),
            )
            return cursor.rowcount == 1

    def recover_processing(self):
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                """
                UPDATE requests
                SET status = 'queued', updated_at = ?
                WHERE status = 'processing'
                """,
                (time.time(),),
            )
            return cursor.rowcount

    def enqueue_blender_command(self, action, payload, command_id=None):
        action = str(action).strip()
        if not action:
            raise ValueError("Blender command action must not be empty")
        if not isinstance(payload, dict):
            raise ValueError("Blender command payload must be a JSON object")
        command_id = str(command_id or uuid4().hex).strip()
        if not command_id or any(ord(char) < 32 for char in command_id):
            raise ValueError("Blender command ID must be a non-empty single line")
        payload_json = self._encode(payload)
        now = time.time()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT action, payload_json FROM blender_commands "
                "WHERE command_id = ?",
                (command_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["action"] != action
                    or existing["payload_json"] != payload_json
                ):
                    connection.rollback()
                    raise ValueError(
                        f"Blender command ID {command_id!r} was reused with different data"
                    )
                connection.commit()
                return command_id
            connection.execute(
                """
                INSERT INTO blender_commands (
                    command_id, action, payload_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, 'queued', ?, ?)
                """,
                (command_id, action, payload_json, now, now),
            )
            connection.commit()
        return command_id

    def claim_blender_command(self, command_id):
        # TODO: Recover commands left processing after a Blender crash using a lease.
        command_id = str(command_id)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM blender_commands WHERE command_id = ?",
                (command_id,),
            ).fetchone()
            if row is None or row["status"] != "queued":
                connection.commit()
                return None
            connection.execute(
                """
                UPDATE blender_commands
                SET status = 'processing', updated_at = ?
                WHERE command_id = ? AND status = 'queued'
                """,
                (time.time(), command_id),
            )
            connection.commit()
        command = dict(row)
        command["payload"] = json.loads(command.pop("payload_json"))
        command["response"] = None
        return command

    def get_blender_command(self, command_id):
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM blender_commands WHERE command_id = ?",
                (str(command_id),),
            ).fetchone()
        if row is None:
            return None
        command = dict(row)
        command["payload"] = json.loads(command.pop("payload_json"))
        command["response"] = (
            json.loads(command.pop("response_json"))
            if command["response_json"] is not None
            else None
        )
        return command

    def complete_blender_command(self, command_id, result):
        return self._finish_blender_command(
            command_id,
            "completed",
            {"result": result},
        )

    def fail_blender_command(self, command_id, error):
        return self._finish_blender_command(
            command_id,
            "failed",
            {"error": str(error)},
        )

    def fail_queued_blender_command(self, command_id, error):
        response_json = self._encode({"error": str(error)})
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                """
                UPDATE blender_commands
                SET status = 'failed', response_json = ?, updated_at = ?
                WHERE command_id = ? AND status = 'queued'
                """,
                (response_json, time.time(), str(command_id)),
            )
            return cursor.rowcount == 1

    def _finish_blender_command(self, command_id, status, response):
        response_json = self._encode(response)
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                """
                UPDATE blender_commands
                SET status = ?, response_json = ?, updated_at = ?
                WHERE command_id = ? AND status = 'processing'
                """,
                (status, response_json, time.time(), str(command_id)),
            )
            return cursor.rowcount == 1
