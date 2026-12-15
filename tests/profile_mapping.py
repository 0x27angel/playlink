#!/usr/bin/env python3
"""Unit checks for the OIDC identity -> PS5 local profile mapping."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("PS5_HOST", "192.0.2.10")
os.environ.setdefault(
    "PLAYLINK_PROFILE_MAP",
    json.dumps({"alice": "Alice", "bob": "Bob", "carol": "Carol"}),
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402


USERS = {
    "dev:alice": {"sub": "dev:alice", "display_name": "Alice Anderson", "email": "alice@example.com"},
    "dev:bob": {"sub": "dev:bob", "display_name": "BobB", "email": "bob@example.com"},
    "dev:carol": {"sub": "dev:carol", "display_name": "Carol", "email": "carol@example.com"},
    "dev:other": {"sub": "dev:other", "display_name": "Other Person", "email": "other@example.com"},
}
CLAIMS = {
    "owner": {"sub": "dev:alice", "holder": "Alice Anderson"},
    "bob": {"sub": "dev:bob", "holder": "BobB"},
    "carol": {"sub": "dev:carol", "holder": "Carol"},
    "other": {"sub": "dev:other", "holder": "Other Person"},
}
PS5_USERS = [
    {"id": 1, "name": "Alice", "foreground": True},
    {"id": 2, "name": "BobB", "foreground": False},
    {"id": 3, "name": "Carol", "foreground": False},
    {"id": 4, "name": "Guest", "foreground": False},
]

app.user_row = lambda sub: USERS.get(sub)
app.get_claim = lambda cid: CLAIMS.get(cid)
app.is_owner = lambda sub: sub == "dev:alice"
app.add_event = lambda *args, **kwargs: None
app.engine_get = lambda *args, **kwargs: (200, {"users": PS5_USERS, "seats": []})
app.GUEST_PROFILE_NAME = "Guest"


def seat(key: str):
    return app._guest_profile_seat(key)[0]


assert app._profile_for_claim(CLAIMS["owner"]) == "Alice"
assert app._profile_for_claim(CLAIMS["bob"]) == "Bob"
assert app._profile_for_claim(CLAIMS["carol"]) == "Carol"
assert app._profile_for_claim(CLAIMS["other"]) == "Guest"

owner = seat("owner")
assert owner == {"player": 2, "user": 1, "name": "Alice", "owner": True}, owner
bob = seat("bob")
assert bob == {"player": 2, "user": 2, "name": "BobB", "owner": False}, bob
carol = seat("carol")
assert carol == {"player": 2, "user": 3, "name": "Carol", "owner": False}, carol
other = seat("other")
assert other == {"player": 2, "user": 4, "name": "Guest", "owner": False}, other

# A friend whose mapped profile is not signed in must fail closed, never fall
# back to the host or another guest profile.
app.engine_get = lambda *args, **kwargs: (200, {"users": PS5_USERS[:2], "seats": []})
try:
    seat("carol")
except app.ClaimFailure as exc:
    assert "Carol" in str(exc), exc
else:
    raise AssertionError("missing Carol profile did not fail closed")

print("PASS OIDC profile mapping: Alice/Bob/Carol/Guest + fail closed")
