"""Une tuile par appareil, dans la grille de son onglet : icône, nom, état en clair et la commande principale
(interrupteur, touches d'un interrupteur multiple). Un clic sur la tuile ouvre ses détails.

Couleurs : celles du thème (classes `on`, `alarm`, `warn`, `offline` de base.css, teintes tirées de
@accent_bg_color, @error_color, @warning_color)."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ..backend import catalog  # noqa: E402
from ..i18n import tr  # noqa: E402
from ..settings import settings  # noqa: E402
from . import texts  # noqa: E402
from .common import shown  # noqa: E402

TILE_ICON = 96                  # icônes couleur bien visibles (demande de Tof)
MOODS = ("on", "off", "alarm", "warn", "idle", "offline", "unknown")


def pulse_tip() -> str:
    return tr("Derrière un télérupteur : chaque appui allume ou éteint la lampe")


def pulse_button(on_click) -> Gtk.Button:
    """Bouton d'une touche derrière un télérupteur : chaque appui fait changer la lampe d'état."""
    b = Gtk.Button(icon_name="media-playlist-repeat-symbolic", valign=Gtk.Align.START,
                   css_classes=["circular", "eu-pulse"], tooltip_text=pulse_tip())
    b.connect("clicked", lambda _b: on_click())
    return b


class Tile(Gtk.FlowBoxChild):
    def __init__(self, win, device: catalog.Device):
        super().__init__()
        self.win = win
        self.device = device
        self.add_css_class("eu-tile-slot")
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["card", "eu-tile"])
        self.card = card
        top = Gtk.Box(spacing=8)
        # icône couleur (style « Smart Home Icons ») ; éteinte ou sans nouvelles : grisée par base.css
        self.icon = Gtk.Image(icon_name=texts.KIND_ICONS.get(device.kind, "euryclee-device"), pixel_size=TILE_ICON,
                              css_classes=["eu-art"], valign=Gtk.Align.CENTER, halign=Gtk.Align.START)
        top.append(self.icon)
        top.append(Gtk.Box(hexpand=True))
        # grand chiffre à droite (température, puissance) et, dessous, l'humidité d'un capteur (demande de Tof)
        bigs = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.START)
        self.big = Gtk.Label(css_classes=["eu-big"], xalign=1)
        bigs.append(self.big)
        self.big_sub = Gtk.Label(css_classes=["eu-big-sub"], xalign=1, visible=False)
        bigs.append(self.big_sub)
        top.append(bigs)
        self.switch = None
        self.outlets: list[Gtk.ToggleButton] = []
        outs = device.power_dps()
        self.pulse = None
        if len(outs) == 1 and device.is_impulse(outs[0].id):
            # derrière un télérupteur : un bouton, pas d'état (la touche ne dit rien de la lampe)
            self.pulse = pulse_button(lambda: self._pulse(outs[0].id))
            top.append(self.pulse)
        elif len(outs) == 1:
            self.switch = Gtk.Switch(valign=Gtk.Align.START)
            self.switch.set_tooltip_text(tr("Allumer ou éteindre"))
            self.switch.connect("notify::active", self._switched)
            top.append(self.switch)
        card.append(top)
        self.name = Gtk.Label(xalign=0, ellipsize=3, css_classes=["heading"], hexpand=True)
        name_row = Gtk.Box(spacing=6, margin_top=6)
        name_row.append(self.name)
        # tuile masquée, montrée parce que « Afficher les tuiles masquées » est activé : sinon rien ne disait
        # pourquoi « Masquer la tuile » semblait sans effet (vu chez Tof)
        self.hidden_mark = None
        if device.id in settings["hidden"]:
            card.add_css_class("eu-hidden")
            self.hidden_mark = Gtk.Image(icon_name="view-conceal-symbolic", css_classes=["dim-label"],
                                         tooltip_text=tr("Tuile masquée, affichée parce que « Afficher les tuiles "
                                                         "masquées » est activé (Préférences → Appareils)"))
            name_row.append(self.hidden_mark)
        card.append(name_row)
        self.state = Gtk.Label(xalign=0, ellipsize=3, css_classes=["dim-label", "caption"])
        card.append(self.state)
        if len(outs) > 1:
            row = Gtk.Box(spacing=6, homogeneous=True, margin_top=6)
            for i, dp in enumerate(outs):
                if device.is_impulse(dp.id):
                    b = Gtk.Button(css_classes=["eu-outlet"], tooltip_text=pulse_tip())
                    b.connect("clicked", lambda _b, dp=dp.id: self._pulse(dp))
                else:
                    b = Gtk.ToggleButton(css_classes=["eu-outlet"])
                    b.connect("toggled", self._outlet)
                b._dp = dp.id
                b._index = i
                self.outlets.append(b)
                row.append(b)
            card.append(row)
        self.set_child(card)
        self._quiet = False
        self.mood = ""
        self.update()

    # ------------------------------------------------ état
    def update(self):
        home = self.win.home
        d = self.device
        dps = home.dps(d.id)
        online = home.is_online(d.id)
        text, mood = texts.status(d, dps, online, home.events.get(d.id))
        self.name.set_label(shown(texts.name_of(d)))
        self.state.set_label(text)
        self.set_tooltip_text(f"{shown(texts.name_of(d))}\n{text}")
        if mood != self.mood:
            for m in MOODS:
                self.card.remove_css_class(m)
            self.card.add_css_class(mood)
            self.mood = mood
        big = sub = ""
        if d.kind == "climate":
            t = d.number(dps, "va_temperature", "temp_current")
            big = f"{texts.number(t)} °C" if t is not None else ""
            h = d.number(dps, "va_humidity", "humidity_value")
            sub = f"💧 {texts.number(h, 0)} %" if h is not None else ""
        elif d.kind == "plug" and d.is_on(dps):
            w = d.number(dps, "cur_power")
            big = f"{texts.number(w)} W" if w is not None and not self.switch else ""
        self.big.set_label(big)
        self.big.set_visible(bool(big))
        self.big_sub.set_label(sub)
        self.big_sub.set_visible(bool(sub))
        if d.kind == "climate" and (big or sub):                 # température et humidité déjà en grand
            pct = d.battery(dps)
            bat = tr(" · batterie {pct} %").format(pct=pct).lstrip(" ·") if pct is not None else ""
            self.state.set_label(bat[:1].upper() + bat[1:])
        self._quiet = True
        if self.switch is not None:
            on = d.is_on(dps)
            self.switch.set_active(bool(on))
            self.switch.set_sensitive(online is not False)
        for b in self.outlets:
            b.set_label(texts.outlet_name(d, b._index))
            if isinstance(b, Gtk.ToggleButton):
                b.set_active(dps.get(b._dp) is True)
            b.set_sensitive(online is not False)
        if self.pulse is not None:
            self.pulse.set_sensitive(online is not False)
        self._quiet = False

    def matches(self, words: list[str]) -> bool:
        hay = texts.fold(texts.name_of(self.device) + " " + self.device.product)
        return all(w in hay for w in words)

    # ------------------------------------------------ commandes
    def _switched(self, sw, *_):
        if not self._quiet:
            if not self.win.home.set_power(self.device.id, sw.get_active()):
                self.win.offline_toast(self.device)
                self.update()

    def _pulse(self, dp: str):
        if not self.win.home.set_power(self.device.id, True, dp):
            self.win.offline_toast(self.device)

    def _outlet(self, b):
        if not self._quiet:
            if not self.win.home.set_power(self.device.id, b.get_active(), b._dp):
                self.win.offline_toast(self.device)
                self.update()
