"""Nutrition: reading the MyFitnessPal export, averages, real need, permission."""

from __future__ import annotations

import io
import time
import zipfile
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import nutrition as api
from app.context import AppContext
from app.db.store import Store
from app.integrations.garmin import normalize_summary
from app.services import nutrition_file
from app.services.nutrition import NutritionService, protein_range, slope
from app.services.nutrition_file import ImportFileError, read_export

HEAD = (
    "Date,Meal,Calories,Fat (g),Saturated Fat,Polyunsaturated Fat,Monounsaturated Fat,Trans Fat,Cholesterol,Sodium (mg),"
    "Potassium,Carbohydrates (g),Fiber,Sugar,Protein (g),Vitamin A,Vitamin C,Calcium,Iron,Note"
)
UPLOAD = {"content-type": "application/octet-stream"}


def ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def row(day: str, meal: str, *amounts: float, note: str = "") -> str:
    kcal, p, c, f = amounts
    return f"{day},{meal},{kcal},{f},1,1,1,0,10,500,300,{c},5.5,12,{p},0,0,0,0,{note}"


def export(*rows: str, head: str = HEAD) -> bytes:
    return "\n".join((head, *rows)).encode()


def zipped(**files: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name.replace("_csv", ".csv").replace("_", "-"), data)
    return out.getvalue()


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api._limiter, "limit", 1000)


@pytest.fixture
def ready(client: TestClient, auth: dict[str, str]) -> dict[str, str]:
    client.headers.update(auth)
    return auth


# -- the file ---------------------------------------------------------------------


def test_reads_meals_and_sums_days() -> None:
    got = read_export(
        export(
            row(ago(1), "Breakfast", 400, 30, 40, 12, note="secret note"),
            row(ago(1), "Breakfast", 100, 5, 10, 4),
            row(ago(1), "Dinner", 700.5, 50, 60, 25),
            row(ago(2), "Lunch", 600, 40, 50, 20),
        )
    )
    day = got["days"][ago(1)]
    assert day["kcal"] == 1200.5 and day["protein_g"] == 85 and day["fiber_g"] == 16.5
    assert [(m["name"], m["kcal"]) for m in day["meals"]] == [("Breakfast", 500), ("Dinner", 700.5)]
    assert "secret" not in str(got) and got["skipped"] == 0 and not got["kilojoule"]
    assert list(got["days"]) == [ago(2), ago(1)]


def test_zip_with_other_files() -> None:
    data = zipped(
        Measurement_Summary_csv=b"Date,Weight\n2025-01-01,80",
        Nutrition_Summary_csv=export(row(ago(3), "Lunch", 500, 30, 50, 20)),
    )
    assert read_export(data)["days"][ago(3)]["kcal"] == 500


@pytest.mark.parametrize(
    ("head", "line"),
    [
        ("Datum;Mahlzeit;Kalorien;Fett (g);Kohlenhydrate (g);Eiweiß (g)", "{de};Mittag;1.234,5;40,5;120;80"),
        ("Datum;Mahlzeit;Kalorien;Fett (g);Kohlenhydrate (g);Eiweiß (g)", "{de};Mittag;1234.5;40.5;120;80"),
        ("Date,Meal,Time,Calories,Fat (g),Carbohydrates (g),Protein (g)", '{iso},Lunch,,"1,234.5",40.5,120,80'),
        ("Datum,Mahlzeit,Kalorien,Fett (g),Kohlenhydrate (g),Protein (g)", '{iso},Mittag,"1234,5","40,5",120,80'),
    ],
)
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
def test_header_variants(head: str, line: str, encoding: str) -> None:
    d = date.today() - timedelta(days=5)
    text = f"{head}\r\n{line.format(iso=d.isoformat(), de=d.strftime('%d.%m.%Y'))}\r\n"
    day = read_export(text.encode(encoding))["days"][d.isoformat()]
    assert (day["kcal"], day["fat_g"], day["protein_g"]) == (1234.5, 40.5, 80)
    assert "fiber_g" not in day  # not in the file: unknown, not zero


def test_kilojoules_are_converted() -> None:
    rows = [row(ago(i + 1), "Day", 2000 * 4.184, 150, 200, 66.7) for i in range(5)]
    got = read_export(export(*rows))
    assert got["kilojoule"] and abs(got["days"][ago(1)]["kcal"] - 2000) < 1
    assert abs(got["days"][ago(1)]["meals"][0]["kcal"] - 2000) < 1


def test_unusable_rows_are_counted_not_guessed() -> None:
    got = read_export(
        export(
            row(ago(1), "A", 500, 1, 1, 1),
            row("03/04/2025", "A", 500, 1, 1, 1),
            row(ago(-1), "A", 500, 1, 1, 1),
            row("2025-02-31", "A", 500, 1, 1, 1),
            f"{ago(2)},A,abc,1,1,1,0,0,0,0,0,1,0,0,1,0,0,0,0,",
            f"{ago(2)},A,-5,1,1,1,0,0,0,0,0,1,0,0,1,0,0,0,0,",
            f"{ago(2)},A,1e9,1,1,1,0,0,0,0,0,1,0,0,1,0,0,0,0,",
            "",
        )
    )
    assert list(got["days"]) == [ago(1)] and got["skipped"] == 5  # a planned day is not an error


def test_meal_names_are_cleaned_and_limited() -> None:
    rows = [row(ago(1), f"Meal {i}", 100, 1, 1, 1) for i in range(30)] + [row(ago(1), "x\x00\u202ey" + "z" * 90, 100, 1, 1, 1)]
    day = read_export(export(*rows))["days"][ago(1)]
    assert len(day["meals"]) == nutrition_file.MAX_MEALS and day["kcal"] == 3100


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"   ",
        b"PK\x03\x04broken",
        b"\x00\xff" * 500,
        b"Date,Weight\n2025-01-01,80",
        HEAD.encode(),
        zipped(readme_csv=b"hello"),
        zipped(),
        HEAD.encode() + b'\n"' + b"x" * 200_000,
    ],
)
def test_other_files_are_refused(data: bytes) -> None:
    with pytest.raises(ImportFileError):
        read_export(data)


def test_zip_bomb_and_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    bomb = zipped(Nutrition_csv=b"0" * (nutrition_file.MAX_CSV_BYTES + 10))
    assert len(bomb) < 100_000
    with pytest.raises(ImportFileError, match="zu groß"):
        read_export(bomb)
    monkeypatch.setattr(nutrition_file, "MAX_ROWS", 3)
    with pytest.raises(ImportFileError, match="zu viele Zeilen"):
        read_export(export(*[row(ago(1), "A", 1, 1, 1, 1)] * 5))


# -- analysis ----------------------------------------------------------------------


def log(store: Store, day: int, kcal: float, protein: float = 150) -> None:
    amounts = {"kcal": kcal, "protein_g": protein, "carbs_g": 200, "fat_g": 70}
    store.replace_nutrition({ago(day): amounts | {"meals": [{"name": "Geheim", **amounts}]}})


def test_import_beats_garmin_and_incomplete_days_do_not_count(store: Store) -> None:
    for i in range(1, 21):
        store.upsert_daily(ago(i), {"calories_eaten": 2000, "calories_total": 2500})
    log(store, 3, 2400)
    log(store, 5, 600)
    log(store, 6, 9000)
    store.upsert_daily(ago(0), {"calories_eaten": 300})
    days = NutritionService(store).days(date.today() - timedelta(days=20), date.today())
    assert days[ago(3)]["kcal"] == 2400 and days[ago(3)]["source"] == "import"
    assert {d: x["state"] for d, x in days.items() if x["state"] != "ok"} == {ago(6): "excessive", ago(5): "partial", ago(0): "open"}
    view = NutritionService(store).overview(28)
    week = view["week"]
    assert (week["days"], week["left_out"], week["kcal"]) == (5, 2, 2080)
    assert week["burned"] == 2500 and week["balance"] == -420
    assert week["macro_days"] == 1 and week["protein_g"] == 150
    assert view["today"]["kcal"] == 300 and len(view["days"]) == len(view["eaten"]) == 28


def test_empty_view(store: Store) -> None:
    view = NutritionService(store).overview(28)
    assert view["week"]["days"] == 0 and view["week"]["kcal"] is None and view["need"]["reason"] == "logged"
    assert view["imported"] is None and view["recent"] == [] and not NutritionService(store).has_data()


def weigh(store: Store, day: int, kg: float) -> None:
    store.upsert_body(f"t:{day}", ago(day), "garmin", {"weight_kg": kg})


def test_need_from_intake_and_weight(store: Store) -> None:
    for i in range(1, 29):
        log(store, i, 2200 + (100 if i % 2 else -100))
        weigh(store, i, 80 + i * 0.06 + (0.2 if i % 3 else -0.2))  # losing 0.42 kg a week
    need = NutritionService(store).overview(28)["need"]
    assert abs(need["value"] - (2200 + 0.06 * 7700)) <= need["margin"] <= 300
    assert need["kg_week"] == pytest.approx(-0.42, abs=0.06)


def test_need_is_withheld_without_enough_data(store: Store) -> None:
    service = NutritionService(store)
    for i in range(1, 12):
        log(store, i, 2200)
        weigh(store, i, 80)
    assert service.overview(28)["need"]["reason"] == "logged"
    for i in range(12, 20):
        log(store, i, 2200)
    assert service.overview(28)["need"]["reason"] == "weighings"  # only eleven days apart
    for i in range(12, 29):
        weigh(store, i, 80 + (4 if i % 2 else -4))
    assert service.overview(28)["need"]["reason"] == "noisy"


def test_helpers() -> None:
    assert (
        protein_range(["muscle", "health"]) == (1.6, 2.2) and protein_range(["endurance"]) == (1.2, 1.8) and protein_range([]) == (0.8, 1.6)
    )
    b, error = slope([(i, 2.0 * i + 1) for i in range(10)])
    assert b == pytest.approx(2) and error == pytest.approx(0, abs=1e-9)


def test_garmin_summary_has_eaten_calories() -> None:
    got = normalize_summary({"calories": {"burnedTotal": 2500, "consumedValue": 1850, "consumedGoal": 2300}})
    assert got["calories_eaten"] == 1850 and got["calories_goal"] == 2300
    assert "calories_eaten" not in normalize_summary({"calories": {"burnedTotal": 2500, "consumedValue": None}})


# -- API ---------------------------------------------------------------------------


def send(client: TestClient, ready: dict[str, str], data: bytes) -> Any:
    return client.post("/api/nutrition/import", content=data, headers=ready | UPLOAD)


def test_import_twice_replaces_the_period(client: TestClient, ready: dict[str, str], ctx: AppContext) -> None:
    r = send(client, ready, export(row(ago(400), "A", 900, 1, 1, 1), row(ago(5), "A", 500, 10, 10, 10), row(ago(3), "A", 700, 10, 10, 10)))
    assert r.status_code == 200 and r.json() == {"days": 3, "first": ago(400), "last": ago(3), "skipped": 0, "kilojoule": False}
    r = send(client, ready, export(row(ago(6), "A", 100, 1, 1, 1), row(ago(3), "A", 800, 10, 10, 10)))
    assert r.status_code == 200
    stored = ctx.store.get_nutrition_range("1900-01-01", "2999-12-31")
    assert {d: x["kcal"] for d, x in stored.items()} == {ago(400): 900, ago(6): 100, ago(3): 800}
    view = client.get("/api/nutrition?days=28", headers=ready).json()
    assert view["imported"] == {"first": ago(400), "last": ago(3), "days": 3}
    assert ctx.store.damaged_records() == []
    raw = ctx.db.conn().execute("SELECT payload_enc FROM nutrition_days").fetchone()[0]
    assert b"kcal" not in raw

    assert client.delete("/api/nutrition", headers=ready).status_code == 200
    assert client.get("/api/nutrition", headers=ready).json()["imported"] is None


def test_import_refusals(client: TestClient, ready: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    good = export(row(ago(3), "A", 700, 10, 10, 10))
    assert client.post("/api/nutrition/import", content=good, headers=UPLOAD | {"x-csrf-token": "x"}).status_code in (401, 403)
    assert client.post("/api/nutrition/import", content=good, headers=ready | {"content-type": "text/plain"}).status_code == 415
    assert send(client, ready, b"nothing").status_code == 422
    assert send(client, ready, b"x" * (nutrition_file.MAX_FILE_BYTES + 1)).status_code == 413
    with api._importing:
        assert send(client, ready, good).status_code == 429
    monkeypatch.setattr(api._limiter, "limit", 0)
    assert send(client, ready, good).status_code == 429
    assert ctx.store.nutrition_span() is None
    assert client.get("/api/nutrition?days=5000", headers=ready).status_code == 422


def test_erasing_health_data_removes_nutrition(ctx: AppContext) -> None:
    log(ctx.store, 1, 2000)
    ctx.store.purge_before(ago(0), 0)
    assert ctx.store.nutrition_span()  # the user's own upload is not subject to the retention limit
    ctx.store.erase_health_data()
    assert ctx.store.nutrition_span() is None


# -- coach ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "preview", "sent"),
    [
        ({}, False, False),
        ({}, True, True),
        ({"ai_consent": True}, False, False),
        ({"ai_consent": True}, True, False),
        ({"ai_consent": True, "ai_share_plan": True}, False, False),
        ({"ai_consent": True, "ai_share_nutrition": True}, False, True),
        ({"ai_consent": True, "ai_share_nutrition": False}, True, False),
    ],
)
def test_coach_gets_nutrition_only_with_permission(ctx: AppContext, settings: dict[str, Any], preview: bool, sent: bool) -> None:
    for i in range(1, 8):
        log(ctx.store, i, 2222)
    ctx.store.set_settings(settings)
    context = ctx.coach.build_context(preview)
    assert ("## Ernährung" in context) is sent and ("2222 kcal" in context) is sent
    assert "Geheim" not in context  # averages only, no meals


def test_permission_is_asked_once_and_can_be_withdrawn(client: TestClient, ready: dict[str, str], ctx: AppContext) -> None:
    def asked() -> bool:
        return bool(client.get("/api/coach/status", headers=ready).json()["ask_nutrition"])

    ctx.store.set_settings({"ai_consent": True, "ai_share_nutrition": None})
    ctx.store.delete_nutrition()
    log(ctx.store, 1, 2000)
    assert asked()
    client.put("/api/settings", json={"ai_share_nutrition": True}, headers=ready)
    assert not asked()
    ctx.store.add_coach_message("assistant", "Du isst 2000 kcal")
    client.put("/api/settings", json={"ai_share_nutrition": False}, headers=ready)
    assert all("2000 kcal" not in m["content"] for m in ctx.coach.chat_messages("Hallo"))
    events = [e["event"] for e in ctx.store.get_audit()]
    assert "privacy.ai_nutrition_shared" in events and "privacy.ai_nutrition_withheld" in events


# -- found by review ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kcal", "macros", "energy_name", "is_kj"),
    [
        (2100, (140, 0, 0), "Calories", False),  # only protein logged
        (2200, (60, 40, 15), "Calories", False),  # macronutrients for part of the day
        (8800, (150, 200, 70), "Calories", True),
        (8800, (150, 0, 0), "Energy (kJ)", True),
        (8800, (150, 0, 0), "Kilojoules", True),
    ],
)
def test_kilojoules_are_not_guessed_from_partly_logged_days(kcal: int, macros: tuple[int, ...], energy_name: str, is_kj: bool) -> None:
    got = read_export(export(*(row(ago(d), "A", kcal, *macros) for d in range(1, 20)), head=HEAD.replace("Calories", energy_name)))
    assert got["kilojoule"] is is_kj
    assert got["days"][ago(1)]["kcal"] == pytest.approx(kcal / 4.184 if is_kj else kcal, abs=0.1)


def test_unfinished_day_is_not_stored() -> None:
    assert list(read_export(export(row(ago(0), "A", 900, 1, 1, 1), row(ago(1), "A", 900, 1, 1, 1)))["days"]) == [ago(1)]


def test_small_decimals_are_not_thousands() -> None:
    head = "Date;Meal;Calories;Fat;Carbohydrates;Protein"
    assert read_export(f"{head}\n{ago(1)};A;1.250;0.125;0,125;1.050,5".encode())["days"][ago(1)] | {"meals": []} == {
        "kcal": 1250,
        "fat_g": 0.1,
        "carbs_g": 0.1,
        "protein_g": 1050.5,
        "meals": [],
    }


def test_hostile_headers_and_damaged_archives_are_refused_quickly() -> None:
    started = time.perf_counter()
    for data in (
        ("Date,Meal,Calories" + " " * 120_000 + "x,Protein\n").encode(),
        b"Date,Meal,Calories,Protein" + b"," * 5_000_000,
        zipped(**{"Nutrition_csv": export(row(ago(1), "A", 1, 1, 1, 1))})[30:],
    ):
        with pytest.raises(ImportFileError):
            read_export(data)
    assert time.perf_counter() - started < 2


def test_need_ignores_weighings_from_before_logging(store: Store) -> None:
    # Ate 2600 (true need), then 2000 and logging since 20 days.
    kg = 80.0
    for d in range(28, 0, -1):
        weigh(store, d, round(kg, 2))
        kg += ((2600 if d > 20 else 2000) - 2600) / 7700
        if d <= 20:
            log(store, d, 2000 + d % 3)
    need = NutritionService(store).overview(28)["need"]
    assert abs(need["value"] - 2600) <= need["margin"]


def test_need_is_withheld_after_a_change_of_diet(store: Store) -> None:
    for d in range(1, 43):
        weigh(store, d, 80)
        log(store, d, 2000 if d <= 14 else 2700)
    assert NutritionService(store).overview(28)["need"]["reason"] == "changing"


def test_averages_do_not_depend_on_the_chosen_range(store: Store) -> None:
    for d in range(1, 300):
        log(store, d, 1700 if d <= 80 else 4100)
        weigh(store, d, 80)
    views = [NutritionService(store).overview(n) for n in (7, 28, 90, 180, 365)]
    for key in ("week", "month", "need", "recent"):
        assert all(v[key] == views[0][key] for v in views), key
    assert views[0]["week"]["days"] == 7 and views[0]["need"]["value"] == 1700


def test_calories_only_days_are_unknown_not_zero_protein(store: Store) -> None:
    for d in range(1, 9):
        log(store, d, 2000, protein=160 if d % 2 else 0)
        if not d % 2:
            store.replace_nutrition(
                {ago(d): {"kcal": 2000, "protein_g": 0, "carbs_g": 0, "fat_g": 0, "fiber_g": 0, "sugar_g": 0, "meals": []}}
            )
    week = NutritionService(store).overview(28)["week"]
    assert week["days"] == 7 and week["macro_days"] == 4 and week["protein_g"] == 160


def test_balance_needs_enough_common_days(store: Store) -> None:
    for d in range(1, 8):
        log(store, d, 2000)
    store.upsert_daily(ago(1), {"calories_total": 3400})
    week = NutritionService(store).overview(28)["week"]
    assert week["balance"] is None and week["burned"] is None


def test_old_data_is_still_found(store: Store) -> None:
    store.upsert_daily(ago(200), {"calories_eaten": 2000})
    view = NutritionService(store).overview(28)
    assert view["has_data"] and not view["recent"]


def test_unreadable_rows_do_not_delete_stored_days(client: TestClient, ready: dict[str, str], ctx: AppContext) -> None:
    send(client, ready, export(*(row(ago(d), "A", 2000, 100, 200, 60) for d in range(1, 11))))
    send(client, ready, export(row(ago(1), "A", 1800, 1, 1, 1), row("03/04/2025", "A", 1, 1, 1, 1), row(ago(10), "A", 1800, 1, 1, 1)))
    days = ctx.store.get_nutrition_range(ago(30), ago(0))
    assert len(days) == 10 and days[ago(1)]["kcal"] == 1800 and days[ago(5)]["kcal"] == 2000
