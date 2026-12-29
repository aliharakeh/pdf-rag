"""How a login in front of the app names people: the "login" section of config.json, used with --login.

The default fits central-auth. Any other login that puts the user in a request header works with
the preset "custom". None of central-auth's header names count then: the other proxy would not
remove them from a request, so a browser could forge them.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, fields
from pathlib import Path

HEADER_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]*")


@dataclass(frozen=True)
class Login:
    user_header: str
    roles_header: str | None = None
    roles_separator: str = ","
    admin_roles: tuple[str, ...] = ()          # Ask, Search, Embedding, Settings
    admin_users: tuple[str, ...] = ()          # the same, by name: for logins without roles
    guest_roles: tuple[str, ...] | None = None  # Ask, Search; None: everyone the login lets through
    sign_out: str | None = None                # address of the "Sign out" link

    def is_admin(self, user: str, roles: set[str]) -> bool:
        return bool(user) and (user in self.admin_users or not roles.isdisjoint(self.admin_roles))

    def may_open(self, user: str, roles: set[str]) -> bool:
        return bool(user) and (self.guest_roles is None or self.is_admin(user, roles) or not roles.isdisjoint(self.guest_roles))


# The roles that central-auth gives in an app. Its super admins arrive as app admins.
CENTRAL_AUTH = Login(user_header="X-Auth-User", roles_header="X-Auth-App-Roles", admin_roles=("app-admin",),
                     guest_roles=("app-guest",), sign_out="/.auth/logout")


def parse_login(section: object) -> Login:
    """Raises ValueError for anything unclear: an ignored typo could let everyone in."""
    if section is None:
        return CENTRAL_AUTH
    if not isinstance(section, dict):
        raise ValueError("login must be an object")
    given = dict(section)
    preset = given.pop("preset", "central-auth")
    if preset == "central-auth":
        if given:
            raise ValueError(f'login: {", ".join(sorted(given))} can only be set together with "preset": "custom"')
        return CENTRAL_AUTH
    if preset != "custom":
        raise ValueError("login.preset must be central-auth or custom")
    unknown = sorted(set(given) - {f.name for f in fields(Login)})
    if unknown:
        raise ValueError(f"login: unknown setting {', '.join(unknown)}")
    given = {k: v for k, v in given.items() if v is not None}

    for key in ("user_header", "roles_header"):
        if key in given and not (isinstance(given[key], str) and HEADER_RE.fullmatch(given[key])):
            raise ValueError(f"login.{key} must be a header name with letters, digits and dashes")
    if "user_header" not in given:
        raise ValueError("login.user_header is required")
    if given["user_header"].lower() == given.get("roles_header", "").lower():
        raise ValueError("login.roles_header must differ from user_header")
    for key in ("admin_roles", "admin_users", "guest_roles"):
        if key in given:
            names = given[key]
            if not (isinstance(names, list) and all(isinstance(n, str) and n and n == n.strip() for n in names)):
                raise ValueError(f"login.{key} must be a list of names")
            given[key] = tuple(names)
    if "roles_header" not in given and any(k in given for k in ("admin_roles", "guest_roles", "roles_separator")):
        raise ValueError("login: roles need roles_header")
    separator = given.get("roles_separator", ",")
    if not (isinstance(separator, str) and len(separator) == 1):
        raise ValueError("login.roles_separator must be one character")
    if any(separator in name for key in ("admin_roles", "guest_roles") for name in given.get(key, ())):
        raise ValueError("login: a role contains the roles_separator")
    sign_out = given.get("sign_out")
    if sign_out is not None and not (isinstance(sign_out, str) and re.fullmatch(r"(https?://[^/\s\\]|/(?![/\\]))[^\s\\]*", sign_out)):
        raise ValueError("login.sign_out must be a path such as /logout, or an address with https://")
    return Login(**given)


def load_login(path: Path) -> Login:
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return CENTRAL_AUTH
    return parse_login(cfg.get("login") if isinstance(cfg, dict) else None)
