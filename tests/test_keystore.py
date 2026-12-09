from pathlib import Path

import pytest

from oci_mcp.errors import AuthenticationError
from oci_mcp.keystore import KeyStore


@pytest.fixture
def store(tmp_path: Path) -> KeyStore:
    return KeyStore(tmp_path / "keys.db")


def test_create_and_verify(store: KeyStore, tmp_path: Path) -> None:
    key_id, token = store.create("alice", ["read"], paths=[str(tmp_path)])
    principal = store.verify(token)
    assert principal.user == "alice"
    assert principal.key_id == key_id
    assert principal.scopes == frozenset({"read"})
    assert principal.paths == (str(tmp_path.resolve()),)
    assert principal.allows_adapter("anything")


def test_secret_is_not_stored(store: KeyStore, tmp_path: Path) -> None:
    _, token = store.create("alice", ["read"])
    secret = token.split(".", 1)[1]
    raw = (tmp_path / "keys.db").read_bytes()
    assert secret.encode() not in raw


@pytest.mark.parametrize("token", ["", "abc", "ocimcp_zz.short", "Bearer ocimcp_x.y"])
def test_malformed_tokens_rejected(store: KeyStore, token: str) -> None:
    with pytest.raises(AuthenticationError) as exc:
        store.verify(token)
    assert exc.value.reason == "malformed"


def test_unknown_key_rejected(store: KeyStore) -> None:
    with pytest.raises(AuthenticationError) as exc:
        store.verify("ocimcp_" + "0" * 12 + "." + "a" * 43)
    assert exc.value.reason == "unknown"


def test_wrong_secret_rejected(store: KeyStore) -> None:
    key_id, _ = store.create("alice", ["read"])
    with pytest.raises(AuthenticationError) as exc:
        store.verify(f"ocimcp_{key_id}." + "a" * 43)
    assert exc.value.reason == "bad_secret"


def test_revoked_key_rejected(store: KeyStore) -> None:
    key_id, token = store.create("alice", ["read"])
    assert store.revoke(key_id) is True
    assert store.revoke(key_id) is False
    with pytest.raises(AuthenticationError) as exc:
        store.verify(token)
    assert exc.value.reason == "revoked"


def test_expired_key_rejected(store: KeyStore, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    _, token = store.create("alice", ["read"], expires_in_days=1)
    real = time.time()
    monkeypatch.setattr(time, "time", lambda: real + 2 * 86400)
    with pytest.raises(AuthenticationError) as exc:
        store.verify(token)
    assert exc.value.reason == "expired"


@pytest.mark.parametrize(
    ("user", "scopes"),
    [("", ["read"]), ("bad user", ["read"]), ("alice", []), ("alice", ["root"])],
)
def test_invalid_create_arguments(store: KeyStore, user: str, scopes: list[str]) -> None:
    with pytest.raises(ValueError, match=r"user|scopes"):
        store.create(user, scopes)


def test_list_never_exposes_hash(store: KeyStore) -> None:
    store.create("alice", ["read", "write"])
    rows = store.list()
    assert len(rows) == 1
    assert "secret_hash" not in rows[0]
    assert rows[0]["scopes"] == ["read", "write"]
