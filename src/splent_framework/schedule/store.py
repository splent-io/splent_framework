"""Where the scheduler keeps who leads, which job runs, and how each went.

Every process of the web server may start a scheduler; the store is how
exactly one of them leads and how a job never overlaps itself, even when
the process that started it went away.

- ``RedisStore``: the product's Redis (``SCHEDULE_REDIS_URL``, else the
  tasks', else ``REDIS_URL``, else the cache's). Shared by every container
  of the product, so a product that runs several gets one leader.
- ``FileStore``: locks on files in a folder of the container (the
  temporary directory). One leader per container, which is what a product
  that runs one container needs. A job's lock is held by the job's own
  process, so it lasts as long as the job does.

Both keep, per job, the minute of its last start, so a run is never made
twice for the same minute, and the outcome of its last run.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import time

logger = logging.getLogger(__name__)


class Claim:
    """A job's right to run, held until :meth:`Store.release`."""

    def __init__(self, job_id: str, fds: tuple[int, ...] = (), token: str = ""):
        self.job_id = job_id
        self.fds = fds  # passed to the job's process, which holds the lock
        self.token = token


class FileStore:
    kind = "file"

    def __init__(self, folder: str):
        self.folder = folder
        self._leader_fd: int | None = None
        os.makedirs(folder, exist_ok=True)
        with contextlib.suppress(OSError):
            # The app user and an operator's `docker exec` share it.
            os.chmod(folder, 0o1777)

    # ── leading ────────────────────────────────────────────────────────
    def lead(self, identity: str, ttl: float) -> bool:
        if self._leader_fd is None:
            fd = self._open("leader.lock")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                return False
            self._leader_fd = fd
        self._update(
            lambda state: state.update(leader={"id": identity, "at": time.time()})
        )
        return True

    def resign(self) -> None:
        if self._leader_fd is not None:
            os.close(self._leader_fd)
            self._leader_fd = None

    # ── one job ───────────────────────────────────────────────────────
    def claim(self, job_id: str, minute: str, ttl: float) -> Claim | None:
        fd = self._open(f"job-{job_id}.lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None  # running, here or in a process that outlived its leader
        started = {}

        def mark(state):
            job = state.setdefault("jobs", {}).setdefault(job_id, {})
            started["again"] = job.get("minute") == minute
            if not started["again"]:
                job["minute"] = minute
                job["running"] = time.time()

        self._update(mark)
        if started["again"]:
            os.close(fd)
            return None
        os.set_inheritable(fd, True)
        return Claim(job_id, fds=(fd,))

    def release(self, claim: Claim) -> None:
        for fd in claim.fds:
            with contextlib.suppress(OSError):
                os.close(fd)

    def running(self, job_id: str) -> bool:
        """Whether the job's lock is held, by whatever process holds it."""
        fd = self._open(f"job-{job_id}.lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        finally:
            os.close(fd)
        return False

    def record(self, job_id: str, result: dict) -> None:
        def write(state):
            job = state.setdefault("jobs", {}).setdefault(job_id, {})
            job["last"] = result
            job.pop("running", None)

        self._update(write)

    def read(self) -> dict:
        return self._load()

    # ── the files ─────────────────────────────────────────────────────
    def _open(self, name: str) -> int:
        path = os.path.join(self.folder, name)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
        with contextlib.suppress(OSError):
            os.chmod(path, 0o666)
        return fd

    def _load(self) -> dict:
        try:
            with open(os.path.join(self.folder, "state.json"), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _update(self, change) -> None:
        fd = self._open("state.lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            state = self._load()
            change(state)
            path = os.path.join(self.folder, "state.json")
            temp = f"{path}.{os.getpid()}"
            with open(temp, "w", encoding="utf-8") as f:
                json.dump(state, f)
            with contextlib.suppress(OSError):
                os.chmod(temp, 0o666)
            os.replace(temp, path)
        finally:
            os.close(fd)


# Renews the leader's key only while it still holds it.
_RENEW = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('pexpire', KEYS[1], ARGV[2])
end
return 0
"""

# Deletes a key only while it holds the caller's token.
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""


class RedisStore:
    kind = "redis"

    def __init__(self, client, prefix: str):
        self.client = client
        self.prefix = prefix.rstrip(":") + ":"

    def _key(self, *parts: str) -> str:
        return self.prefix + ":".join(parts)

    def lead(self, identity: str, ttl: float) -> bool:
        key = self._key("leader")
        ms = int(ttl * 1000)
        if self.client.set(key, identity, nx=True, px=ms):
            led = True
        else:
            led = bool(self.client.eval(_RENEW, 1, key, identity, ms))
        if led:
            self.client.set(
                self._key("heartbeat"), json.dumps({"id": identity, "at": time.time()})
            )
        return led

    def resign(self) -> None:
        return None  # the key expires with its ttl

    def claim(self, job_id: str, minute: str, ttl: float) -> Claim | None:
        token = f"{os.getpid()}:{time.time()}"
        running = self._key("job", job_id, "running")
        if not self.client.set(running, token, nx=True, ex=max(int(ttl), 1)):
            return None
        last = self._key("job", job_id, "minute")
        previous = self.client.getset(last, minute)
        if isinstance(previous, bytes):
            previous = previous.decode()
        if previous == minute:
            self.client.eval(_RELEASE, 1, running, token)
            return None
        return Claim(job_id, token=token)

    def release(self, claim: Claim) -> None:
        self.client.eval(
            _RELEASE, 1, self._key("job", claim.job_id, "running"), claim.token
        )

    def running(self, job_id: str) -> bool:
        return bool(self.client.exists(self._key("job", job_id, "running")))

    def record(self, job_id: str, result: dict) -> None:
        self.client.hset(self._key("results"), job_id, json.dumps(result))

    def read(self) -> dict:
        state: dict = {"jobs": {}}
        heartbeat = self.client.get(self._key("heartbeat"))
        if heartbeat:
            with contextlib.suppress(ValueError):
                state["leader"] = json.loads(heartbeat)
        for job_id, raw in (self.client.hgetall(self._key("results")) or {}).items():
            if isinstance(job_id, bytes):
                job_id = job_id.decode()
            with contextlib.suppress(ValueError):
                state["jobs"].setdefault(job_id, {})["last"] = json.loads(raw)
        return state
