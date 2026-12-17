"""Phase 3: the PC reads a local copy of the Turso database (an embedded replica) instead of Turso.

Only on the PC, and only with HUB_LOCAL_REPLICA=1 in .env (needs `pip install libsql`).
    - reads (SELECT / WITH) come from data\\turso_replica.db on the PC's disk: no Turso rows read;
    - every write still goes to Turso over HTTP (turso.Connection), exactly as before;
    - the copy is brought up to date (libsql sync: only the changed pages travel) when it is older
      than HUB_REPLICA_SYNC seconds (default 20), and after the PC's own writes, so the PC always
      reads what it wrote;
    - live tables the website and PC talk through (pc_jobs, pc_shots, sessions) are always read from
      Turso, so a button pressed on the website starts on the PC at once.
If libsql is missing, or the copy cannot be made or read, the hub silently uses Turso as before.
"""
import os
import re
import threading
import time

from . import config
from .turso import Row

LIVE = re.compile(r"\b(pc_jobs|pc_shots|sessions|logins)\b", re.I)
READ = re.compile(r"^\s*(SELECT|WITH)\b", re.I)
QUIET_AFTER_WRITE = 3.0        # seconds: while writes are coming, read from Turso; sync once they stop
WAIT_FOR_COPY = 0.2            # seconds a read waits for the local copy before asking Turso instead

# 17 Dec 2026: the copy is opened and synced in a background thread. Before, the sync ran inside the lock
# every request takes (writes and login checks too) and has no time limit: one slow or stuck sync made every
# page wait - a refresh kept loading. Now nothing waits for a sync; while one runs, reads go to Turso.
_lock = threading.RLock()      # the one shared libsql connection: held while reading it or syncing it
_rep = None                    # that connection, once opened
_state = dict(synced=0.0, wrote=0.0, dirty=False, failed=0.0, error="", syncing=False, opening=False)
_cred = {}


def enabled():
    if config.ON_VERCEL:
        return False
    v = str(os.environ.get("HUB_LOCAL_REPLICA") or config.read_env().get("HUB_LOCAL_REPLICA", "")).strip().lower()
    return v in ("1", "true", "yes", "on")


def _sync_every():
    try:
        return max(2.0, float(config.read_env().get("HUB_REPLICA_SYNC") or 20))
    except ValueError:
        return 20.0


def _background(name, fn):
    threading.Thread(target=fn, name=name, daemon=True).start()


def _open_later():
    """Open the local copy (first sync included) in the background; until then reads go to Turso."""
    if _rep is not None or _state["opening"] or not _cred:
        return
    if time.time() - _state["failed"] < 300:   # failed recently: do not retry on every request
        return
    _state["opening"] = True

    def run():
        global _rep
        try:
            import libsql
            path = os.path.join(config.DATA_DIR, "turso_replica.db")
            con = libsql.connect(path, sync_url=_cred["url"].strip(), auth_token=_cred["token"].strip())
            started = time.time()
            con.sync()
            with _lock:
                _rep = con
            _state.update(synced=started, error="")
            if _state["wrote"] <= started:
                _state["dirty"] = False
            print("Local Turso copy ready:", path)
        except Exception as e:  # noqa: BLE001
            _state.update(failed=time.time(), error=str(e))
            print("Local Turso copy not used (reading Turso directly):", e)
        finally:
            _state["opening"] = False
    _background("replica-open", run)


def _sync_later():
    """Bring the copy up to date in the background (one sync at a time)."""
    if _rep is None or _state["syncing"]:
        return
    _state["syncing"] = True

    def run():
        started = time.time()
        try:
            with _lock:
                _rep.sync()
            _state.update(synced=started)
            if _state["wrote"] <= started:     # no write of ours came while it synced
                _state["dirty"] = False
        except Exception as e:  # noqa: BLE001
            _state["error"] = f"sync: {e}"
        finally:
            _state["syncing"] = False
    _background("replica-sync", run)


def info():
    return dict(enabled=enabled(), ready=_rep is not None, synced=_state["synced"], error=_state["error"],
                syncing=_state["syncing"])


class _Rows:
    """A cursor over rows already read (dict rows, like turso.Cursor)."""

    def __init__(self, rows):
        self._rows = rows
        self.lastrowid, self.rowcount = None, -1

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class Hybrid:
    """Turso connection whose reads come from the local copy when it is safe to. Never waits for a sync."""

    def __init__(self, remote, rep=None):
        self.remote = remote

    @staticmethod
    def _local_ok(sql):
        """True when this read may come from the copy now. Starts a sync when one is due (in the background)."""
        if not READ.match(sql) or LIVE.search(sql):
            return False
        if _rep is None:
            _open_later()
            return False
        now = time.time()
        if _state["dirty"]:                    # our own write is not in the copy yet: Turso has it
            if now - _state["wrote"] >= QUIET_AFTER_WRITE:
                _sync_later()
            return False
        if now - _state["synced"] > _sync_every():
            _sync_later()                      # meanwhile the copy is at most a sync older: fine for reading
        return not _state["syncing"]

    def _local(self, stmts):
        """[(sql, args)] read from the copy, or None (copy busy or failed: ask Turso)."""
        if getattr(self.remote, "_queue", None) or not all(self._local_ok(sql) for sql, _ in stmts):
            return None
        if not _lock.acquire(timeout=WAIT_FOR_COPY):
            return None
        try:
            out = []
            for sql, args in stmts:
                cur = _rep.execute(sql, tuple(args or ()))
                names = [d[0] for d in (cur.description or [])]
                out.append([Row(zip(names, r)) for r in cur.fetchall()])
            return out
        except Exception:  # noqa: BLE001 - e.g. a table made after the last sync: ask Turso
            return None
        finally:
            _lock.release()

    def execute(self, sql, args=()):
        got = self._local([(sql, args)])
        if got is not None:
            return _Rows(got[0])
        if not READ.match(sql):
            self._wrote()
        return self.remote.execute(sql, args)

    def read_many(self, stmts):
        got = self._local(stmts)
        return got if got is not None else self.remote.read_many(stmts)

    def _wrote(self):
        _state.update(dirty=True, wrote=time.time())

    def executemany(self, sql, seq):
        self._wrote()
        return self.remote.executemany(sql, seq)

    def executescript(self, script):
        self._wrote()
        return self.remote.executescript(script)

    def commit(self):
        if getattr(self.remote, "_queue", None):
            self._wrote()
        out = self.remote.commit()
        if _state["dirty"]:
            _state["wrote"] = time.time()
        return out

    def __getattr__(self, name):
        return getattr(self.remote, name)


def wrap(remote, url, token):
    """The remote connection itself, or a Hybrid when the local copy is on (it opens in the background)."""
    if not enabled():
        return remote
    _cred.update(url=url, token=token)
    _open_later()
    return Hybrid(remote)
