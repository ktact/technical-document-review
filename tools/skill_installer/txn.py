"""plan -> validate -> apply -> verify -> commit, with lock, journal and rollback.

Single-file writes use a temporary file in the same directory followed by
``os.replace``.  Multi-file atomicity is approximated with backups and an
operation journal: on a normal failure the completed operations are rolled
back; after a crash the journal remains and ``recover`` restores the backups.
Lock, journal and backups live in ``.skill-installations/.work/`` and must
not be committed.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .plan import LEDGER_DIR, Plan, file_state
from .textfile import sha256

WORK = f"{LEDGER_DIR}/.work"


class TxnError(Exception):
    """I/O or transaction failure (exit 3)."""


class ConcurrentChange(TxnError):
    pass


def ledger_path(target: Path, skill_id: str) -> Path:
    return target / LEDGER_DIR / f"{skill_id}.json"


def journal_path(target: Path) -> Path:
    return target / WORK / "journal.json"


def pending_journal(target: Path) -> dict | None:
    jp = journal_path(target)
    if jp.is_file():
        try:
            return json.loads(jp.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"corrupt": True}
    return None


def _atomic_write(path: Path, data: bytes, mode: int | None) -> None:
    tmp = path.parent / f".{path.name}.tmp-skillinst-{os.getpid()}"
    old_mode = None
    if mode is None and path.exists():
        old_mode = path.stat().st_mode & 0o777
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode if mode is not None else (old_mode if old_mode is not None else 0o644))
    os.replace(tmp, path)


def _fault(n_done: int) -> None:
    """Test hooks: simulate a failure or a hard crash after N operations."""
    fail = os.environ.get("SKILL_INSTALLER_FAIL_AFTER")
    if fail is not None and n_done >= int(fail):
        raise OSError("simulated write failure (SKILL_INSTALLER_FAIL_AFTER)")
    crash = os.environ.get("SKILL_INSTALLER_CRASH_AFTER")
    if crash is not None and n_done >= int(crash):
        os._exit(99)


class Lock:
    def __init__(self, target: Path):
        self.path = target / WORK / "lock"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            raise ConcurrentChange(f"another installer run holds {self.path}; if no run is active, delete the lock file")
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return self

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        _cleanup_work(self.path.parent.parent.parent)


def _cleanup_work(target: Path) -> None:
    work = target / WORK
    if work.is_dir() and not any(work.iterdir()):
        work.rmdir()
    led = target / LEDGER_DIR
    if led.is_dir() and not any(led.iterdir()):
        led.rmdir()


def _check_expect(target: Path, op: dict) -> None:
    kind, cur = file_state(target, op["path"])
    exp = op.get("expect")
    if op["op"] in ("write", "delete"):
        if exp is None and kind != "absent":
            raise ConcurrentChange(f"{op['path']} appeared after planning")
        if exp is not None and (kind != "file" or cur != exp):
            raise ConcurrentChange(f"{op['path']} changed after planning")
    elif op["op"] == "unlink":
        if kind != "link" or cur != exp:
            raise ConcurrentChange(f"{op['path']} changed after planning")
    elif op["op"] == "symlink":
        if kind != "absent":
            raise ConcurrentChange(f"{op['path']} exists; cannot create symlink")


def apply_plan(target: Path, plan: Plan, skill_id: str) -> list[str]:
    """Apply ``plan`` transactionally.  Returns notes."""
    target = target.resolve()
    if pending_journal(target):
        raise TxnError("an unfinished installer journal exists; run `recover` first")
    notes: list[str] = []
    with Lock(target):
        work = target / WORK
        backups = work / "backup"
        backups.mkdir(parents=True, exist_ok=True)
        journal = {"skill_id": skill_id, "action": plan.action, "ops": []}
        jp = journal_path(target)

        def save_journal():
            tmp = jp.with_suffix(".tmp")
            tmp.write_text(json.dumps(journal, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, jp)

        save_journal()
        done = 0
        try:
            for i, op in enumerate(plan.ops):
                _fault(done)
                p = target / op["path"]
                entry = {"op": op["op"], "path": op["path"]}
                if op["op"] in ("write", "delete", "unlink", "symlink"):
                    _check_expect(target, op)
                if op["op"] in ("write", "delete") and p.is_file():
                    b = backups / str(i)
                    shutil.copy2(p, b)
                    entry["backup"] = str(b.relative_to(target))
                if op["op"] == "unlink":
                    entry["link"] = os.readlink(p)
                journal["ops"].append(entry)
                save_journal()  # record intent before acting
                if op["op"] == "write":
                    _atomic_write(p, op["data"], op.get("mode"))
                elif op["op"] == "delete":
                    p.unlink()
                elif op["op"] == "unlink":
                    p.unlink()
                elif op["op"] == "symlink":
                    os.symlink(op["link"], p)
                elif op["op"] == "mkdir":
                    if not p.is_dir():
                        p.mkdir()
                    else:
                        entry["existed"] = True
                elif op["op"] == "rmdir":
                    try:
                        p.rmdir()
                    except FileNotFoundError:
                        entry["skipped"] = True
                    except OSError:
                        entry["skipped"] = True
                        notes.append(f"{op['path']}: directory not empty; left in place")
                entry["done"] = True
                save_journal()
                done += 1
            _fault(done)
            # verify
            for op in plan.ops:
                if op["op"] == "write":
                    kind, cur = file_state(target, op["path"])
                    if kind != "file" or cur != op["hash"]:
                        raise TxnError(f"verification failed for {op['path']}")
                if op["op"] == "symlink":
                    kind, cur = file_state(target, op["path"])
                    if kind != "link" or cur != op["link"]:
                        raise TxnError(f"verification failed for {op['path']}")
            # commit: the ledger is written last
            lp = ledger_path(target, skill_id)
            if plan.ledger is None:
                if lp.exists():
                    lp.unlink()
            else:
                lp.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write(lp, (json.dumps(plan.ledger, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"), 0o644)
        except BaseException as e:
            failures = _rollback(target, journal)
            jp.unlink(missing_ok=True)
            shutil.rmtree(backups, ignore_errors=True)
            msg = f"installation failed and was rolled back: {e}"
            if failures:
                msg += "; NOT restored: " + "; ".join(failures)
            if isinstance(e, ConcurrentChange):
                raise ConcurrentChange(msg) from e
            raise TxnError(msg) from e
        jp.unlink(missing_ok=True)
        shutil.rmtree(backups, ignore_errors=True)
    return notes


def _rollback(target: Path, journal: dict) -> list[str]:
    failures = []
    for entry in reversed(journal["ops"]):
        p = target / entry["path"]
        try:
            op = entry["op"]
            if op in ("write", "delete"):
                if entry.get("backup"):
                    b = target / entry["backup"]
                    if b.exists():
                        shutil.copy2(b, p.parent / f".{p.name}.restore")
                        os.replace(p.parent / f".{p.name}.restore", p)
                elif op == "write" and p.exists() and not p.is_symlink():
                    p.unlink()
            elif op == "unlink":
                if not os.path.lexists(p):
                    os.symlink(entry["link"], p)
            elif op == "symlink":
                if p.is_symlink():
                    p.unlink()
            elif op == "mkdir" and not entry.get("existed"):
                if p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
            elif op == "rmdir" and entry.get("done") and not entry.get("skipped"):
                p.mkdir(exist_ok=True)
        except OSError as e:
            failures.append(f"{entry['path']} ({e})")
    return failures


def recover(target: Path) -> dict:
    """Roll back an interrupted run using its journal."""
    target = target.resolve()
    j = pending_journal(target)
    if j is None:
        return {"status": "clean", "restored": [], "failed": []}
    if j.get("corrupt"):
        return {"status": "corrupt", "restored": [], "failed": ["journal is not valid JSON; restore from version control manually"]}
    failures = _rollback(target, j)
    restored = [e["path"] for e in j["ops"] if f"{e['path']} (" not in " ".join(failures)]
    if not failures:
        journal_path(target).unlink(missing_ok=True)
        shutil.rmtree(target / WORK / "backup", ignore_errors=True)
        lock = target / WORK / "lock"
        lock.unlink(missing_ok=True)
        _cleanup_work(target)
    return {"status": "recovered" if not failures else "partial", "restored": restored, "failed": failures,
            "action": j.get("action")}


def hash_bytes(data: bytes) -> str:
    return sha256(data)
