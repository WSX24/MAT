from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import time

SESSION_SECONDS = 7 * 24 * 60 * 60
CSRF_SECONDS = 2 * 60 * 60


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def session_expiry(created_at: str) -> str:
    created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    return (created + timedelta(seconds=SESSION_SECONDS)).isoformat(timespec="seconds").replace("+00:00", "Z")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=16384, r=8, p=1, dklen=64)
    return f"scrypt$16384$8$1${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, n, r, p, salt, digest = encoded.split("$")
        if algorithm != "scrypt" or (n, r, p) != ("16384", "8", "1"):
            return False
        candidate = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=64)
        return hmac.compare_digest(candidate.hex(), digest)
    except (ValueError, TypeError):
        return False


# Missing accounts still perform the same password derivation as existing accounts.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(24))


def csrf_token(secret: str, session_token: str = "") -> str:
    payload = f"{secrets.token_urlsafe(24)}.{int(time.time()) + CSRF_SECONDS}"
    signature = hmac.new(secret.encode(), f"{payload}.{session_token}".encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def valid_csrf(value: str, secret: str, session_token: str = "") -> bool:
    try:
        nonce, expires, signature = value.split(".")
        if not nonce or int(expires) <= time.time():
            return False
        expected = hmac.new(secret.encode(), f"{nonce}.{expires}.{session_token}".encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature, expected)
    except (ValueError, TypeError):
        return False
