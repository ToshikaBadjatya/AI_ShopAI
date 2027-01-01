"""Persistent user info - the saved profile, read and written by category.

A thin layer over `UserInfoMemory` and the same `user_memory` table: one row per
user, every call made with the user's own access token so row level security
applies. It adds three things the raw store lacks: type-checked partial saves,
one call that turns the row into "what we know" (`fetch_user_context`), and a
getter per category so a caller can ask for only body, clothing, colours and so
on.

Personal data (gender, location, sizes) passes through here. Nothing in this
module logs or prints a value.
"""

from typing import Any, Optional

from shopai.memory.base import Memory
from shopai.memory.user_memory import (
    LIST_FIELDS,
    TEXT_FIELDS,
    UserInfoMemory,
    user_id_from_token,
)

# One table drives grouping, the missing list and the getters. A new column is
# one entry here plus a migration.
FIELDS_BY_CATEGORY: dict[str, tuple[str, ...]] = {
    "body": ("height", "body_type", "skin_tone", "undertone",
             "color_season", "contrast_level"),
    "clothing": ("preferred_pieces", "preferred_fabrics",
                 "size_top", "size_bottom", "size_shoe"),
    "colors": ("colors_that_work", "colors_to_avoid"),
    "preferences": ("preferred_styles",),
    "identity": ("gender", "city", "country", "culture_summary"),
    "other": ("details",),
}

_CATEGORY_OF = {f: c for c, fields in FIELDS_BY_CATEGORY.items() for f in fields}


def _empty(value: Any) -> bool:
    """Unset."""
    return value is None or value == "" or value == [] or value == {}


def categorize(row: dict) -> dict[str, dict]:
    """Group a stored row by category, leaving out empty fields."""
    grouped: dict[str, dict] = {category: {} for category in FIELDS_BY_CATEGORY}
    for field, category in _CATEGORY_OF.items():
        value = row.get(field)
        if not _empty(value):
            grouped[category][field] = value
    return grouped


def _label(field: str) -> str:
    return field.replace("_", " ").capitalize()


def _facts(grouped: dict[str, dict]) -> list[str]:
    """Short sentences for a prompt. Location reads as one line."""
    facts: list[str] = []
    for category, known in grouped.items():
        if category == "other":
            facts += [f"{key}: {value}" for key, value in known.get("details", {}).items()]
            continue
        for field, value in known.items():
            if field in ("city", "country"):
                continue
            shown = ", ".join(value) if isinstance(value, list) else value
            facts.append(f"{_label(field)}: {shown}")
        if category == "identity" and (place := [known[f] for f in ("city", "country")
                                                  if f in known]):
            facts.append(f"Location: {', '.join(place)}")
    return facts


def _check_type(field: str, value: Any) -> Any:
    """Validate one value and turn the clearing form into what the column holds."""
    if field in TEXT_FIELDS:
        if not isinstance(value, str):
            raise ValueError(f"{field} must be text")
    elif field in LIST_FIELDS:
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{field} must be a list of text")
    elif field == "details" and not isinstance(value, dict):
        raise ValueError("details must be a dict")
    return value


class PersistentUserInfo(Memory):
    """The saved profile for one user, by category.

    Facts the agent learns are written once when a run ends and only if the
    shopper stated them; the profile is read once at the start of a run. This
    class does neither on its own - the caller decides when.
    """

    name = "persistent_user_info"

    def __init__(self) -> None:
        self._store = UserInfoMemory()

    # ---------------------------------------------------------------- guards

    def _verify(self, user_id: str, access_token: str) -> None:
        """The id must be the one the token was issued to."""
        if not user_id:
            raise ValueError("No user id.")
        if not access_token:
            raise RuntimeError("An access token is required: user memory is per-user.")
        if user_id_from_token(access_token) != user_id:
            raise PermissionError("The user id does not match the access token.")

    # ------------------------------------------------------------------ save

    def save_user_info(self, user_id: str, fields: dict, access_token: str = "") -> dict:
        """Save key-value fields for a user; only the keys sent are written.

        `None` is skipped, `""` or `[]` clears, a list replaces the stored list,
        and keys that are not profile fields are merged into `details`.
        """
        self._verify(user_id, access_token)

        row: dict[str, Any] = {}
        extras: dict[str, Any] = {}
        for field, value in (fields or {}).items():
            if value is None:
                continue
            if field in _CATEGORY_OF:
                row[field] = _check_type(field, value)
            else:
                extras[field] = value

        if extras or "details" in row:
            current = self._store.read(user_id, access_token=access_token).get("details") or {}
            row["details"] = {**current, **row.get("details", {}), **extras}

        return self._store.write(user_id, row, access_token=access_token)

    # ----------------------------------------------------------------- fetch

    def _row(self, user_id: str, access_token: str) -> dict:
        self._verify(user_id, access_token)
        return self._store.read(user_id, access_token=access_token)

    def fetch_user_context(self, user_id: str, access_token: str = "") -> dict:
        """Everything known about the user: `known` by category, `facts`
        as sentences, `missing` fields, and `updated_at`."""
        row = self._row(user_id, access_token)
        grouped = categorize(row)
        known_fields = {f for group in grouped.values() for f in group}
        missing = [f for f in _CATEGORY_OF if f != "details" and f not in known_fields]
        return {
            "known": grouped,
            "facts": _facts(grouped),
            "missing": missing,
            "updated_at": row.get("updated_at", ""),
        }

    # --------------------------------------------------------------- getters

    def _category(self, category: str, user_id: str, access_token: str,
                  row: Optional[dict]) -> dict:
        if row is None:
            row = self._row(user_id, access_token)
        return categorize(row)[category]

    def get_body(self, user_id: str, access_token: str = "", row: Optional[dict] = None) -> dict:
        return self._category("body", user_id, access_token, row)

    def get_clothing(self, user_id: str, access_token: str = "", row: Optional[dict] = None) -> dict:
        return self._category("clothing", user_id, access_token, row)

    def get_colors(self, user_id: str, access_token: str = "", row: Optional[dict] = None) -> dict:
        return self._category("colors", user_id, access_token, row)

    def get_preferences(self, user_id: str, access_token: str = "",
                        row: Optional[dict] = None) -> dict:
        return self._category("preferences", user_id, access_token, row)

    def get_identity(self, user_id: str, access_token: str = "", row: Optional[dict] = None) -> dict:
        return self._category("identity", user_id, access_token, row)

    def get_other(self, user_id: str, access_token: str = "", row: Optional[dict] = None) -> dict:
        """Details kept loosely, returned flat: {key: value}."""
        return self._category("other", user_id, access_token, row).get("details", {})

    # ----------------------------------------------------------- ABC aliases

    def read(self, key: str = "", *, access_token: str = "", **_: Any) -> dict:
        return self.fetch_user_context(key, access_token)

    def write(self, key: str = "", values: Optional[dict] = None, *,
              access_token: str = "", **_: Any) -> dict:
        return self.save_user_info(key, values or {}, access_token)

    def delete(self, key: str = "", *, access_token: str = "", **_: Any) -> bool:
        self._verify(key, access_token)
        return self._store.delete(key, access_token=access_token)
