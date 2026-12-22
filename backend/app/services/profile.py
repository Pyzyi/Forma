"""User profile with explicit data provenance.

Each attribute can come from a device sync (Garmin, Hevy) or from the user.
Synced values are stored under ``sync:<field>``; user entries under
``manual:<field>``. A manual entry overrides the synced value until the user
resets it – so the two sources never silently overwrite each other, and the UI
can always show where a number comes from.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from ..db.store import Store


class ProfileValidationError(ValueError):
    pass


@dataclass(frozen=True)
class FieldSpec:
    kind: str  # number | int | date | choice | multi | text | bool
    syncable: bool = False
    lo: float = 0
    hi: float = 0
    choices: tuple[str, ...] = ()
    max_len: int = 0
    digits: int = 1  # decimal places kept for "number" fields


GOALS = ("muscle", "strength", "fat_loss", "endurance", "health", "performance", "mobility")
SPORTS = ("strength", "running", "cycling", "swimming", "hiit", "yoga", "team", "hiking", "other")

FIELDS: dict[str, FieldSpec] = {
    "nickname": FieldSpec("text", max_len=40),
    "birth_date": FieldSpec("date", syncable=True),
    "sex": FieldSpec("choice", syncable=True, choices=("male", "female", "other")),
    "height_cm": FieldSpec("number", syncable=True, lo=100, hi=250),
    "weight_kg": FieldSpec("number", syncable=True, lo=30, hi=300),
    "body_fat_percent": FieldSpec("number", syncable=True, lo=3, hi=60),
    "max_hr": FieldSpec("int", syncable=True, lo=120, hi=230),
    "vo2max": FieldSpec("number", syncable=True, lo=10, hi=95),
    "lactate_threshold_hr": FieldSpec("int", syncable=True, lo=80, hi=220),
    "experience_level": FieldSpec("choice", choices=("beginner", "intermediate", "advanced", "elite")),
    "training_years": FieldSpec("number", lo=0, hi=60),
    "goals": FieldSpec("multi", choices=GOALS),
    "sports": FieldSpec("multi", choices=SPORTS),
    "days_per_week": FieldSpec("int", lo=1, hi=7),
    "session_minutes": FieldSpec("int", lo=15, hi=240),
    "equipment": FieldSpec("choice", choices=("gym", "home_full", "home_basic", "bodyweight")),
    "limitations": FieldSpec("text", max_len=500),
    "share_limitations_with_ai": FieldSpec("bool"),
    "sleep_goal_h": FieldSpec("number", lo=5, hi=11, digits=2),
    "target_weight_kg": FieldSpec("number", lo=30, hi=300),
    "coach_tone": FieldSpec("choice", choices=("direct", "supportive", "analytical")),
}

REQUIRED_FOR_ONBOARDING = ("birth_date", "sex", "height_cm", "weight_kg", "experience_level", "goals", "days_per_week")


# Profile fields that are health data (Art. 9 GDPR) and are removed together
# with measurements by "Gesundheitsdaten löschen". Preferences (goals, tone …) stay.
HEALTH_FIELDS: tuple[str, ...] = (
    "weight_kg",
    "body_fat_percent",
    "max_hr",
    "vo2max",
    "lactate_threshold_hr",
    "limitations",
    "share_limitations_with_ai",
    "target_weight_kg",
)


def validate_value(field: str, value: Any) -> Any:
    spec = FIELDS.get(field)
    if spec is None:
        raise ProfileValidationError("Unbekanntes Feld.")
    if value is None:
        return None
    if spec.kind in ("number", "int"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ProfileValidationError(f"{field}: Zahl erwartet")
        if not spec.lo <= value <= spec.hi:
            raise ProfileValidationError(f"{field}: Wert außerhalb von {spec.lo:g}–{spec.hi:g}")
        return int(value) if spec.kind == "int" else round(float(value), spec.digits)
    if spec.kind == "date":
        if not isinstance(value, str):
            raise ProfileValidationError(f"{field}: Datum erwartet")
        try:
            d = date.fromisoformat(value)
        except ValueError as exc:
            raise ProfileValidationError(f"{field}: ungültiges Datum") from exc
        age = (date.today() - d).days / 365.25
        if not 13 <= age <= 110:
            raise ProfileValidationError("Das Alter muss zwischen 13 und 110 Jahren liegen.")
        return d.isoformat()
    if spec.kind == "choice":
        if value not in spec.choices:
            raise ProfileValidationError(f"{field}: ungültige Auswahl")
        return value
    if spec.kind == "multi":
        if not isinstance(value, list) or not all(v in spec.choices for v in value):
            raise ProfileValidationError(f"{field}: ungültige Auswahl")
        return sorted(set(value), key=spec.choices.index)
    if spec.kind == "text":
        if not isinstance(value, str):
            raise ProfileValidationError(f"{field}: Text erwartet")
        cleaned = "".join(ch for ch in value if ch.isprintable() or ch == "\n").strip()
        if len(cleaned) > spec.max_len:
            raise ProfileValidationError(f"{field}: maximal {spec.max_len} Zeichen")
        return cleaned or None
    if spec.kind == "bool":
        if not isinstance(value, bool):
            raise ProfileValidationError(f"{field}: true/false erwartet")
        return value
    raise ProfileValidationError(field)


def age_from(birth_date: str | None, today: date | None = None) -> int | None:
    if not birth_date:
        return None
    b = date.fromisoformat(birth_date)
    t = today or date.today()
    return t.year - b.year - ((t.month, t.day) < (b.month, b.day))


class ProfileService:
    def __init__(self, store: Store) -> None:
        self.store = store

    def apply_synced(self, values: dict[str, Any], source: str) -> None:
        current = self.store.get_profile()
        for field, value in values.items():
            spec = FIELDS.get(field)
            if spec is None or not spec.syncable or value is None:
                continue
            try:
                clean = validate_value(field, value)
            except ProfileValidationError:
                continue
            existing = current.get(f"sync:{field}")
            if existing is None or existing.value != clean or existing.source != source:
                self.store.set_profile_field(f"sync:{field}", clean, source, False)

    def update_manual(self, values: dict[str, Any]) -> None:
        cleaned = {field: validate_value(field, value) for field, value in values.items()}
        for field, value in cleaned.items():
            if value is None:
                self.store.delete_profile_field(f"manual:{field}")
            else:
                self.store.set_profile_field(f"manual:{field}", value, "manual", True)

    def reset_to_synced(self, field: str) -> None:
        if field not in FIELDS:
            raise ProfileValidationError("Unbekanntes Feld.")
        self.store.delete_profile_field(f"manual:{field}")

    def effective(self, latest_body: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        """Merged view: {field: {value, source, overridden, synced_value}}."""
        rows = self.store.get_profile()
        out: dict[str, dict[str, Any]] = {}
        for field in FIELDS:
            manual = rows.get(f"manual:{field}")
            synced = rows.get(f"sync:{field}")
            synced_value, synced_source = (synced.value, synced.source) if synced else (None, None)
            # The most recent body measurement beats the static device profile.
            if latest_body and field in ("weight_kg", "body_fat_percent"):
                key = "weight_kg" if field == "weight_kg" else "fat_percent"
                if latest_body.get(key) is not None:
                    source_key = "source" if field == "weight_kg" else "fat_source"
                    synced_value = latest_body[key]
                    synced_source = latest_body.get(source_key) or latest_body.get("source", "garmin")
                own = latest_body.get("own", {}).get(key)
                if own and manual and own > (date.fromtimestamp(manual.updated_at).isoformat(), manual.updated_at):
                    manual = None  # the later own measurement counts, not the older profile entry
            if manual is not None:
                out[field] = {
                    "value": manual.value,
                    "source": "manual",
                    "overridden": synced_value is not None,
                    "synced_value": synced_value,
                    "synced_source": synced_source,
                }
            elif synced_value is not None:
                out[field] = {
                    "value": synced_value,
                    "source": synced_source,
                    "overridden": False,
                    "synced_value": synced_value,
                    "synced_source": synced_source,
                }
            else:
                out[field] = {"value": None, "source": None, "overridden": False, "synced_value": None, "synced_source": None}
        return out

    def values(self, latest_body: dict[str, Any] | None = None) -> dict[str, Any]:
        return {k: v["value"] for k, v in self.effective(latest_body).items()}

    def missing_required(self, latest_body: dict[str, Any] | None = None) -> list[str]:
        vals = self.values(latest_body)
        return [f for f in REQUIRED_FOR_ONBOARDING if vals.get(f) in (None, [], "")]
