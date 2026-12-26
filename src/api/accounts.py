"""Accounts and logins, kept on this computer.

Passwords and recovery codes are stored only as salted scrypt hashes, and session
tokens as SHA-256 hashes, so the database does not contain anything that logs in.
"""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

MIN_PASSWORD, MAX_PASSWORD = 10, 128
MAX_FAILURES, WAIT_SECONDS = 5, 60  # tries from one address
MAX_ANYWHERE = 50  # tries on one account from all addresses together
MAX_FROM_ADDRESS = 30  # tries from one address on all accounts together
SIGN_UPS_AN_HOUR, SIGN_UPS_A_DAY = 3, 50  # through the link: from one address, and from all
SESSION_SECONDS = 30 * 86400
_NAME = re.compile(r"[A-Za-z0-9_.-]{3,30}")
_COST = (2**15, 8, 3)  # scrypt n, r, p: about 0.2 s and 32 MB for each check
_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # none that look alike

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password TEXT NOT NULL, recovery TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS invites (code TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sign_ups (open INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS adders (user_id INTEGER PRIMARY KEY);
"""


class AccountError(ValueError):
    """The message is for the person; `status` is the HTTP answer."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class User:
    id: int
    name: str


_hashing = threading.Semaphore(4)  # keeps many logins at once from filling the memory


def _scrypt(secret: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _hashing:
        return hashlib.scrypt(secret.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r)


def _hash(secret: str) -> str:
    salt = os.urandom(16)
    return "$".join([*map(str, _COST), salt.hex(), _scrypt(secret, salt, *_COST).hex()])


def _matches(secret: str, stored: str) -> bool:
    n, r, p, salt, expected = stored.split("$")
    found = _scrypt(secret, bytes.fromhex(salt), int(n), int(r), int(p))
    return hmac.compare_digest(found, bytes.fromhex(expected))


_NOBODY = _hash(secrets.token_hex())  # checked for unknown names, so they take as long


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _new_code() -> str:
    letters = "".join(secrets.choice(_LETTERS) for _ in range(16))
    return "-".join(letters[i:i + 4] for i in range(0, 16, 4))


def _plain(code: str) -> str:
    return re.sub(r"[\s-]", "", code).upper()


def _check_password(name: str, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"Please use a password of at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise AccountError(f"Please use a password of at most {MAX_PASSWORD} characters.")
    if password.lower() == name.lower() or len(set(password)) < 4:
        raise AccountError("That password is too easy to guess. Please choose another.")


class Accounts:
    """Each call opens its own connection, so any thread may use it."""

    def __init__(self, database: Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.clock = time.time
        self._failures: dict[tuple[str, str], list[float]] = {}
        self._made: dict[str, list[float]] = {}  # sign-ups by address, never written to disk
        self._lock = threading.Lock()
        with self._open() as db, db:
            db.executescript(_SCHEMA)

    def _open(self):
        return closing(sqlite3.connect(self.database, timeout=30))

    def _run(self, sql: str, values: tuple = ()) -> list[tuple]:
        with self._open() as db, db:
            return db.execute(sql, values).fetchall()

    def _attempt(self, name: str, address: str) -> None:
        """Count a try before checking it, so guesses made at the same moment count too.

        Counting by address keeps a stranger's guesses from locking the real person out.
        """
        name, now = name.lower(), self.clock()
        with self._lock:
            self._failures = {who: recent for who, tries in self._failures.items()
                              if (recent := [t for t in tries if now - t < WAIT_SECONDS])}
            here = self._failures.setdefault((name, address), [])
            anywhere = sum(len(tries) for (who, _), tries in self._failures.items() if who == name)
            from_here = sum(len(tries) for (_, at), tries in self._failures.items()
                            if at == address)
            if (len(here) >= MAX_FAILURES or anywhere >= MAX_ANYWHERE
                    or address and from_here >= MAX_FROM_ADDRESS):
                raise AccountError("Too many tries. Please wait a minute and try again.", 429)
            here.append(now)

    def _succeeded(self, name: str, address: str) -> None:
        with self._lock:
            self._failures.pop((name.lower(), address), None)

    def _find(self, name: str) -> tuple[User | None, str, str]:
        found = self._run("SELECT id, name, password, recovery FROM users WHERE name = ?", (name,))
        if not found:
            return None, _NOBODY, _NOBODY
        user_id, exact, password, recovery = found[0]
        return User(user_id, exact), password, recovery

    def first(self) -> User | None:
        """The first account: it receives older chats and looks after the shared PDFs."""
        found = self._run("SELECT id, name FROM users ORDER BY id LIMIT 1")
        return User(*found[0]) if found else None

    def let_add(self, user: User, allowed: bool) -> None:
        """Let another account add PDFs although there is a public link."""
        self._run("INSERT OR IGNORE INTO adders VALUES (?)" if allowed
                  else "DELETE FROM adders WHERE user_id = ?", (user.id,))

    def can_add(self, user: User) -> bool:
        return bool(self._run("SELECT 1 FROM adders WHERE user_id = ?", (user.id,)))

    def is_open(self) -> bool:
        """Whether anyone with the link may sign up, without an invite."""
        return self._run("SELECT open FROM sign_ups") == [(1,)]

    def set_open(self, allowed: bool) -> None:
        with self._open() as db, db:
            db.execute("DELETE FROM sign_ups")
            db.execute("INSERT INTO sign_ups VALUES (?)", (int(allowed),))

    def _count_sign_up(self, address: str) -> None:
        now = self.clock()
        [(today,)] = self._run("SELECT COUNT(*) FROM users WHERE created > ?", (now - 86400,))
        with self._lock:
            self._made = {where: recent for where, times in self._made.items()
                          if (recent := [t for t in times if now - t < 3600])}
            here = self._made.setdefault(address, [])
            if len(here) >= SIGN_UPS_AN_HOUR or today >= SIGN_UPS_A_DAY:
                raise AccountError("Many new accounts were made just now. Please try again "
                                   "later.", 429)
            here.append(now)

    def sign_up(self, name: str, password: str, address: str = "") -> tuple[User, str]:
        """Returns the account and its recovery code, which cannot be shown again.

        An address means it comes through the public link, where sign-ups are limited.
        """
        name = name.strip()
        if not _NAME.fullmatch(name):
            raise AccountError("Please use a username of 3 to 30 letters, numbers, dots, dashes "
                               "or underscores.")
        _check_password(name, password)
        if address:
            if self._find(name)[0]:
                raise AccountError("That username is taken. Please choose another.")
            self._count_sign_up(address)
        code = _new_code()
        try:
            [(user_id,)] = self._run(
                "INSERT INTO users (name, password, recovery, created) VALUES (?, ?, ?, ?) "
                "RETURNING id", (name, _hash(password), _hash(_plain(code)), self.clock()))
        except sqlite3.IntegrityError as error:
            raise AccountError("That username is taken. Please choose another.") from error
        return User(user_id, name), code

    def log_in(self, name: str, password: str, address: str = "") -> User:
        name = name.strip()
        self._attempt(name, address)
        user, stored, _ = self._find(name)
        if not _matches(password, stored) or user is None:
            raise AccountError("That username and password don't match.")
        self._succeeded(name, address)
        return user

    def _set_password(self, user: User, password: str) -> None:
        with self._open() as db, db:
            db.execute("UPDATE users SET password = ? WHERE id = ?", (_hash(password), user.id))
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user.id,))

    def change_password(self, user: User, current: str, new: str, address: str = "") -> None:
        """Every login of this account ends, including the one asking."""
        self.check(user, current, address)
        _check_password(user.name, new)
        self._set_password(user, new)

    def recover(self, name: str, code: str, new: str, address: str = "") -> tuple[User, str]:
        """Set a new password with the recovery code. Returns the code that replaces it."""
        name = name.strip()
        self._attempt(name, address)
        user, _, stored = self._find(name)
        if not _matches(_plain(code), stored) or user is None:
            raise AccountError("That username and recovery code don't match.")
        self._succeeded(name, address)
        return user, self.reset(user, new)

    def check(self, user: User, password: str, address: str = "") -> None:
        """Ask for the password again before something that cannot be undone."""
        self._attempt(user.name, address)
        if not _matches(password, self._find(user.name)[1]):
            raise AccountError("Your current password isn't right.")
        self._succeeded(user.name, address)

    def delete(self, user: User) -> None:
        with self._open() as db, db:
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user.id,))
            db.execute("DELETE FROM adders WHERE user_id = ?", (user.id,))
            db.execute("DELETE FROM users WHERE id = ?", (user.id,))

    def reset(self, user: User, new: str) -> str:
        _check_password(user.name, new)
        fresh = _new_code()
        self._run("UPDATE users SET recovery = ? WHERE id = ?", (_hash(_plain(fresh)), user.id))
        self._set_password(user, new)
        return fresh

    def named(self, name: str) -> User | None:
        return self._find(name.strip())[0]

    def invite(self, renew: bool = False) -> str:
        """The code in the invite link. Renewing it ends the old link."""
        with self._open() as db, db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT code FROM invites").fetchone()
            if found and not renew:
                return found[0]
            code = "".join(secrets.choice(_LETTERS) for _ in range(12))
            db.execute("DELETE FROM invites")
            db.execute("INSERT INTO invites VALUES (?)", (code,))
        return code

    def start_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        with self._open() as db, db:
            db.execute("DELETE FROM sessions WHERE expires < ?", (self.clock(),))
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)",
                       (_digest(token), user_id, self.clock() + SESSION_SECONDS))
        return token

    def end_session(self, token: str) -> None:
        self._run("DELETE FROM sessions WHERE token = ?", (_digest(token),))

    def who(self, token: str | None) -> User | None:
        if not token:
            return None
        found = self._run("SELECT u.id, u.name FROM sessions s JOIN users u ON u.id = s.user_id "
                          "WHERE s.token = ? AND s.expires > ?", (_digest(token), self.clock()))
        return User(*found[0]) if found else None
