"""Integration factory – swaps in synthetic fakes in demo mode."""

from __future__ import annotations

from typing import Any

from .garmin import GarminConnector
from .hevy import HevyClient
from .openrouter import OpenRouterClient


class Integrations:
    def __init__(self, demo: bool, garmin_region: str = "global") -> None:
        self.demo = demo
        if demo:
            from .fakes import FakeGarminConnector

            self.garmin: Any = FakeGarminConnector()
        else:
            self.garmin = GarminConnector(garmin_region)

    def hevy(self, api_key: str) -> Any:
        if self.demo:
            from .fakes import FakeHevyClient

            return FakeHevyClient(api_key)
        return HevyClient(api_key)

    def openrouter(self, api_key: str) -> Any:
        if self.demo:
            from .fakes import FakeOpenRouterClient

            return FakeOpenRouterClient(api_key)
        return OpenRouterClient(api_key)
