"""Application object graph, built once at startup."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Settings
from .core.auth import DeviceTrust, LoginThrottle, SessionManager, SetupCode
from .core.crypto import KeyRing, load_or_create_master_key
from .core.guard import WriteGuard
from .core.ratelimit import RateLimiter
from .db.database import Database
from .db.store import Store
from .integrations import Integrations
from .services.analytics import Analytics
from .services.body import BodyService
from .services.coach import CoachService
from .services.insights import InsightService
from .services.labs import LabService
from .services.nutrition import NutritionService
from .services.plan import PlanService
from .services.profile import ProfileService
from .services.sync import SyncEngine


@dataclass
class AppContext:
    settings: Settings
    db: Database
    store: Store
    sessions: SessionManager
    throttle: LoginThrottle
    devices: DeviceTrust
    setup_code: SetupCode
    integrations: Integrations
    sync: SyncEngine
    analytics: Analytics
    profile: ProfileService
    plan: PlanService
    body: BodyService
    labs: LabService
    nutrition: NutritionService
    insights: InsightService
    coach: CoachService
    ai_limiter: RateLimiter
    guard: WriteGuard

    @property
    def has_user(self) -> bool:
        return self.db.conn().execute("SELECT 1 FROM app_user WHERE id = 1").fetchone() is not None

    @property
    def onboarding_complete(self) -> bool:
        return self.store.get_meta("onboarding_complete") == "1"


def build_context(settings: Settings) -> AppContext:
    db = Database(settings.db_path)
    db.migrate()
    in_use = db.conn().execute("SELECT 1 FROM meta WHERE key = 'key_check'").fetchone() is not None
    if in_use and not settings.master_key_b64 and not settings.key_file.exists():
        # Creating a new key here would invite the operator to back up the wrong one.
        raise RuntimeError(f"Die Schlüsseldatei fehlt: {settings.key_file}. Bitte aus dem Backup wiederherstellen; Forma startet nicht.")
    keys = KeyRing(load_or_create_master_key(settings.key_file, settings.master_key_b64))
    store = Store(db, keys)
    store.verify_master_key()
    integrations = Integrations(demo=settings.demo_mode, garmin_region=settings.garmin_region)
    analytics = Analytics(store)
    guard = WriteGuard()
    return AppContext(
        settings=settings,
        db=db,
        store=store,
        sessions=SessionManager(store, settings.session_idle_minutes, settings.session_absolute_hours),
        throttle=LoginThrottle(),
        devices=DeviceTrust(store),
        setup_code=SetupCode(settings.setup_code),
        integrations=integrations,
        sync=SyncEngine(store, integrations, settings.initial_backfill_days, guard),
        analytics=analytics,
        profile=ProfileService(store),
        plan=PlanService(store),
        body=BodyService(store),
        labs=LabService(store),
        nutrition=NutritionService(store),
        insights=InsightService(store, analytics),
        coach=CoachService(store, analytics),
        ai_limiter=RateLimiter(limit=20, window_s=60),
        guard=guard,
    )
