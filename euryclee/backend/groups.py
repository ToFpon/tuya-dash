"""Groupes de lumières d'Euryclée (demande de Tof) : propres à Euryclée, 100 % LOCAUX. Les groupes de Smart Life
vivent dans le cloud de Tuya et ne sont ni dans le devices.json du wizard ni dans le protocole local : on ne les lit
pas. Un groupe = un nom + des membres, « id » (tout l'appareil) ou « id:dp » (une touche d'un interrupteur
multiple), rangés dans les réglages (`groups`). Commandé membre par membre (`Home.set_group_power` /
`set_group_brightness`), en local, espacé comme toute commande.

Sert aussi à Mentor (Describe : un « appareil » d'identifiant `group:<id>`) : « allume le séjour » allume le groupe,
sans les scènes « Séjour » / « ambiance » que Tof avait créées pour Alexa (pas d'« inverser » pour une lampe)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Optional

PREFIX = "group:"


@dataclass
class Group:
    id: str
    name: str
    members: list = field(default_factory=list)      # "dev_id" ou "dev_id:dp"

    @property
    def key(self) -> str:
        """Identifiant vu de l'extérieur (D-Bus, tuiles) : distinct de tout appareil."""
        return PREFIX + self.id

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "members": list(self.members)}


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def split_member(member: str) -> tuple[str, Optional[str]]:
    dev, _sep, dp = member.partition(":")
    return dev, (dp or None)


def load(value) -> list[Group]:
    """Groupes lus dans les réglages ; entrées abîmées ignorées (réglages écrits à la main)."""
    out, seen = [], set()
    if not isinstance(value, list):
        return out
    for item in value:
        if not isinstance(item, dict):
            continue
        gid, name, members = item.get("id"), item.get("name"), item.get("members")
        if not (isinstance(gid, str) and gid and isinstance(name, str) and name.strip() and isinstance(members, list)):
            continue
        if gid in seen:
            continue
        seen.add(gid)
        members = [m for m in dict.fromkeys(members) if isinstance(m, str) and m]
        out.append(Group(gid, name.strip(), members))
    return out


def dump(groups: list[Group]) -> list[dict]:
    return [g.to_dict() for g in groups]


def by_key(groups: list[Group], key: str) -> Optional[Group]:
    if key.startswith(PREFIX):
        key = key[len(PREFIX):]
    return next((g for g in groups if g.id == key), None)
