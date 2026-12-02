"""Fonctionnalités facultatives d'Euryclée, toutes désactivables sans redémarrage.

Chaque fonctionnalité se consulte au moment de l'usage (enabled(id)), jamais à l'import :
Préférences → Fonctionnalités l'active ou la coupe tout de suite. (Repris d'Éos.)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from .i18n import tr
from .settings import settings


@dataclass(frozen=True)
class Feature:
    id: str
    title: str
    description: str
    icon: str
    default: bool = True
    available: Optional[Callable[[], bool]] = None    # composant indispensable présent ? (sinon grisée)
    missing: str = ""                                 # ce qu'il faut installer


FEATURES = [
    Feature("discovery", tr("Trouver les appareils Wi-Fi"),
            tr("Écouter les annonces des appareils sur le réseau local pour connaître leur adresse, même quand "
               "elle change"),
            "network-wireless-symbolic"),
    Feature("alerts", tr("Alertes de sécurité"),
            tr("Une notification quand un détecteur de fumée se déclenche, qu'une télécommande d'alarme envoie un "
               "SOS ou que la sirène sonne"),
            "dialog-warning-symbolic"),
    Feature("door_alerts", tr("Ouvertures"),
            tr("Une notification à chaque porte ou fenêtre ouverte"),
            "door-symbolic", default=False),
    Feature("cloud_scenes", tr("Scènes et automatisations (cloud)"),
            tr("Un onglet pour lancer vos scènes Smart Life et activer ou couper vos automatisations. Seule partie "
               "d'Euryclée qui passe par Internet : elle utilise l'API cloud de Tuya et les clés du tinytuya.json"),
            "euryclee-scenes-symbolic", default=False),
    Feature("battery_alerts", tr("Batteries faibles"),
            tr("Une notification quand la batterie d'un capteur ou d'une télécommande faiblit"),
            "battery-caution-symbolic"),
]

FEATURES.append(Feature(
    "background", tr("Arrière-plan"),
    tr("Une icône dans la barre du haut ; fermer la fenêtre la cache seulement : connexions, alertes et commandes "
       "vocales (Mentor) continuent. Quitter : menu de l'icône ou Ctrl+Q"),
    "euryclee-device-symbolic"))

BY_ID = {f.id: f for f in FEATURES}


def enabled(fid: str) -> bool:
    f = BY_ID.get(fid)
    if f is None:
        return False
    value = settings["features"].get(fid, f.default)
    return value if isinstance(value, bool) else f.default     # « "no" » écrit à la main ne vaut pas vrai


def blocked(fid: str) -> bool:
    f = BY_ID.get(fid)
    return f is not None and f.available is not None and not f.available()


def set_enabled(fid: str, value: bool):
    feats = dict(settings["features"])
    feats[fid] = bool(value)
    settings["features"] = feats
