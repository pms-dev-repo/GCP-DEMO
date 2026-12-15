from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class ModuleDefinition:
    key: str
    label: str
    icon: str
    section: str
    renderer: Callable[[], None] | None = None
    parent: str | None = None


MODULES = (
    # Main
    ModuleDefinition(
        "dashboard",
        "Dashboard",
        "▣",
        "main",
    ),

    # Front Desk Workspace > Guest Communications
    ModuleDefinition(
        "communications",
        "Guest Letters",
        "✉",
        "front_desk",
        parent="Guest Communications",
    ),
    ModuleDefinition(
        "confirmation_letters",
        "Confirmation Letters",
        "✉",
        "front_desk",
        parent="Guest Communications",
    ),
    ModuleDefinition(
        "guest_sms",
        "Guest SMS",
        "💬",
        "front_desk",
        parent="Guest Communications",
    ),
    ModuleDefinition(
        "guest_folios",
        "Guest Folios",
        "▤",
        "front_desk",
        parent="Guest Communications",
    ),
    ModuleDefinition(
        "templates",
        "Template Studio",
        "▤",
        "front_desk",
        parent="Guest Communications",
    ),
    ModuleDefinition(
        "guest_transportation",
        "Guest Transportation",
        "🚐",
        "front_desk",
        parent="Guest Communications",
    ),

    # Legacy / optional modules
    ModuleDefinition(
        "registration_cards",
        "Registration Cards",
        "▤",
        "front_desk",
        parent="Pre Check-in",
    ),
    ModuleDefinition(
        "checkout",
        "Check-Out",
        "⇥",
        "front_desk",
    ),
    ModuleDefinition(
        "flight_center",
        "Flight Center",
        "✈",
        "front_office",
        parent="Front Office",
    ),
    ModuleDefinition(
        "history",
        "Document History",
        "◷",
        "main",
    ),

    # Management
    ModuleDefinition(
        "reports",
        "Reports",
        "▤",
        "management",
    ),
    ModuleDefinition(
        "administration",
        "Administration",
        "⚙",
        "management",
    ),

    # Optional
    ModuleDefinition(
        "settings",
        "Settings",
        "◉",
        "management",
    ),
    ModuleDefinition(
        "about",
        "About GCP",
        "ⓘ",
        "help",
    ),
)


def get_module(module_key: str) -> ModuleDefinition | None:
    return next(
        (module for module in MODULES if module.key == module_key),
        None,
    )
