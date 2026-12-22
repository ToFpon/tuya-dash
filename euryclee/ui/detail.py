"""Détails d'un appareil (vraie fenêtre, une par appareil) : toutes ses commandes selon sa nature — luminosité,
blanc chaud / froid et couleur d'une lampe, mesures d'une prise, nom de chaque touche d'un interrupteur,
volume d'une sirène —, ses informations et tous ses points de données bruts. Tenue à jour en direct.

Curseurs : la valeur part 250 ms après le dernier mouvement (une ampoule Zigbee noyée de commandes en
rate) ; pendant qu'on tient le curseur, les annonces de l'appareil ne le font pas sauter."""

from __future__ import annotations

from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..backend import catalog  # noqa: E402
from ..i18n import tr  # noqa: E402
from ..settings import settings  # noqa: E402
from . import texts, tiles  # noqa: E402
from .common import DialogWindow, combo_row, plain, shown  # noqa: E402

SEND_DELAY_MS = 250
PRESETS = [(0, 1000), (30, 1000), (55, 1000), (120, 1000), (200, 1000), (240, 1000), (290, 1000), (330, 900)]


def _hsv_css(h: int, s: int) -> str:
    import colorsys
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360, s / 1000, 1)
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


class SliderRow(Adw.PreferencesRow):
    """Ligne « titre … valeur » puis un curseur sur toute la largeur (comme le son des Paramètres de GNOME) ;
    `on_change(fraction)` après un court délai."""

    def __init__(self, title: str, on_change: Callable[[float], None], icon_start: str = "", icon_end: str = "",
                 css: str = "", subtitle: str = ""):
        # Adw.PreferencesRow, pas Gtk.ListBoxRow : Adw.PreferencesGroup ne met dans sa liste que les siennes
        super().__init__(title=title, activatable=False, selectable=False)
        self.on_change = on_change
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=10, margin_bottom=8,
                      margin_start=12, margin_end=12)
        top = Gtk.Box(spacing=6)
        self.title = Gtk.Label(label=title, xalign=0, hexpand=True)
        top.append(self.title)
        if subtitle:
            top.append(Gtk.Label(label=subtitle, css_classes=["dim-label", "caption"]))
        self.value_label = Gtk.Label(css_classes=["dim-label", "numeric"], width_chars=5, xalign=1)
        top.append(self.value_label)
        box.append(top)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(False)
        if css:
            self.scale.add_css_class(css)
        line = Gtk.Box(spacing=6)
        if icon_start:
            line.append(Gtk.Image(icon_name=icon_start, css_classes=["dim-label"]))
        line.append(self.scale)
        if icon_end:
            line.append(Gtk.Image(icon_name=icon_end, css_classes=["dim-label"]))
        box.append(line)
        self.set_child(box)
        self._quiet = False
        self._timer = 0
        self.held = False
        self.scale.connect("value-changed", self._moved)
        drag = Gtk.GestureClick()
        drag.connect("pressed", lambda *_: setattr(self, "held", True))
        drag.connect("released", lambda *_: setattr(self, "held", False))
        drag.connect("stopped", lambda *_: setattr(self, "held", False))
        self.scale.add_controller(drag)

    def set_fraction(self, f: Optional[float], text: str = ""):
        if self.held or self._timer:
            return
        self._quiet = True
        self.scale.set_value(0 if f is None else f * 100)
        self._quiet = False
        self.value_label.set_label(text or ("—" if f is None else f"{int(round(f * 100))} %"))

    def _moved(self, scale):
        self.value_label.set_label(f"{int(round(scale.get_value()))} %")
        if self._quiet:
            return
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(SEND_DELAY_MS, self._send)

    def _send(self):
        self._timer = 0
        self.on_change(self.scale.get_value() / 100)
        return False


class DetailWindow(DialogWindow):
    def __init__(self, win, device: catalog.Device):
        super().__init__(title=shown(texts.name_of(device)), content_width=480, content_height=640)
        self.win = win
        self.home = win.home
        self.device = device
        self.add_css_class("eu-detail")
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.toasts = Adw.ToastOverlay()
        self.toast_overlay = self.toasts
        page = Adw.PreferencesPage()
        self.toasts.set_child(page)
        view.set_content(self.toasts)
        self.set_child(view)
        self._quiet = False
        self.updaters: list[Callable[[dict], None]] = []

        head = Adw.PreferencesGroup()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_bottom=6)
        bubble = Gtk.Image(icon_name=texts.KIND_ICONS.get(device.kind, "euryclee-device"), pixel_size=120,
                           css_classes=["eu-art"], halign=Gtk.Align.CENTER)
        self.bubble = bubble
        box.append(bubble)
        self.state_label = Gtk.Label(css_classes=["title-3"], wrap=True, justify=Gtk.Justification.CENTER)
        box.append(self.state_label)
        head.add(box)
        page.add(head)

        kind = device.kind
        if kind == "light":
            for grp in self._light():
                page.add(grp)
        elif kind == "switch":
            page.add(self._switches())
        elif kind == "plug":
            page.add(self._plug())
        elif kind == "siren":
            page.add(self._siren())
        elif device.power_dps():
            page.add(self._switches())
        events = self._events()
        if events is not None:
            page.add(events)
        self.cloud_group = self._cloud_group()
        if self.cloud_group is not None:
            page.add(self.cloud_group)
        device_settings = self._device_settings()
        if device_settings is not None:
            page.add(device_settings)
        page.add(self._settings_group())
        page.add(self._info())
        page.add(self._raw())
        self.home.listeners.append(self._changed)
        self.connect("close-request", self._closing)
        self.refresh()

    def _closing(self, *_):
        if self._changed in self.home.listeners:
            self.home.listeners.remove(self._changed)
        sp = self.win.scenes_page
        if sp is not None and self._fill_cloud in sp.listeners:
            sp.listeners.remove(self._fill_cloud)
        return False

    def _changed(self, kind, dev_id, *rest):
        if dev_id == self.device.id or (kind == "link" and self.home.root_of(self.device.id)
                                        and dev_id == self.home.root_of(self.device.id).id):
            self.refresh()

    def _set(self, dps: dict):
        if not self.home.set(self.device.id, dps):
            from .common import toast
            toast(self.toasts, tr("« {name} » n'est pas joignable").format(name=shown(texts.name_of(self.device))))
            self.refresh()

    # ------------------------------------------------ groupes
    def _light(self) -> list[Adw.PreferencesGroup]:
        d = self.device
        g = Adw.PreferencesGroup(title=tr("Éclairage"))
        power = next(iter(d.power_dps()), None)
        if power is None:               # lampe sans points de données (refusés par le cloud) : la fenêtre s'ouvre
            return []
        row = Adw.SwitchRow(title=tr("Allumée"))
        row.connect("notify::active", lambda r, *_: None if self._quiet else self._set({power.id: r.get_active()}))
        g.add(row)
        self.updaters.append(lambda dps: row.set_active(dps.get(power.id) is True))
        mode = d.mode_dp()
        bright, temp, colour = d.bright_dp(), d.temp_dp(), d.colour_dp()
        if bright is not None or colour is not None:
            r = SliderRow(tr("Luminosité"), lambda f: self._bright(f), "night-light-symbolic", "weather-clear-symbolic")
            g.add(r)
            self.updaters.append(lambda dps: r.set_fraction(d.brightness(dps)))
        groups = [g]
        tint = g
        if colour is not None and mode is not None:
            # Adw.PreferencesGroup range ses LIGNES avant tout autre widget : les boutons Blanc / Couleur vont
            # dans l'en-tête du groupe, pas entre les lignes
            tint = Adw.PreferencesGroup(title=tr("Lumière"))
            modes = Gtk.Box(css_classes=["linked"], valign=Gtk.Align.CENTER)
            white_b = Gtk.ToggleButton(label=tr("Blanc"))
            colour_b = Gtk.ToggleButton(label=tr("Couleur"), group=white_b)
            modes.append(white_b)
            modes.append(colour_b)
            white_b.connect("toggled", lambda b: None if self._quiet or not b.get_active()
                            else self._set({mode.id: "white", power.id: True}))
            colour_b.connect("toggled", lambda b: None if self._quiet or not b.get_active()
                             else self._set({mode.id: "colour", power.id: True}))
            tint.set_header_suffix(modes)
            groups.append(tint)
        white_row = None
        if temp is not None:
            white_row = SliderRow(tr("Blanc"), lambda f: self._set({temp.id: temp.raw_of_fraction(f), **(
                {mode.id: "white"} if mode is not None and colour is not None else {})}),
                css="eu-temp-scale", subtitle=tr("chaud ← → froid"))
            tint.add(white_row)
            self.updaters.append(lambda dps: white_row.set_fraction(temp.fraction(dps.get(temp.id)), " "))
        if colour is not None:
            hue = SliderRow(tr("Teinte"), lambda f: self._colour(h=int(f * 360)), css="eu-hue-scale")
            sat = SliderRow(tr("Saturation"), lambda f: self._colour(s=int(f * 1000)))
            tint.add(hue)
            tint.add(sat)
            presets = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=8,
                                  min_children_per_line=4, halign=Gtk.Align.CENTER, margin_top=12, column_spacing=8,
                                  row_spacing=8, homogeneous=True)
            for h, s in PRESETS:
                b = Gtk.Button(css_classes=["circular", "eu-swatch"], tooltip_text=tr("Couleur"))
                prov = Gtk.CssProvider()
                prov.load_from_data(f"button {{ background: {_hsv_css(h, s)}; min-width: 30px; min-height: 30px; }}",
                                    -1)
                b.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
                b.connect("clicked", lambda *_, h=h, s=s: self._colour(h=h, s=s))
                presets.append(b)
            tint.add(presets)

            def upd_col(dps):
                in_colour = d.in_colour(dps)
                (colour_b if in_colour else white_b).set_active(True)
                hue.set_visible(in_colour)
                sat.set_visible(in_colour)
                presets.set_visible(in_colour)
                if white_row is not None:
                    white_row.set_visible(not in_colour)
                hsv = catalog.parse_hsv(dps.get(colour.id))
                if hsv:
                    hue.set_fraction(hsv[0] / 360, f"{hsv[0]}°")
                    sat.set_fraction(hsv[1] / 1000)
            self.updaters.append(upd_col)
        return groups

    def _bright(self, f: float):
        d = self.device
        mode, colour = d.mode_dp(), d.colour_dp()
        state = self.home.dps(d.id)
        if colour is not None and mode is not None and state.get(mode.id) == "colour":
            self._colour(v=max(10, int(f * 1000)))
        else:
            b = d.bright_dp()
            self._set({b.id: b.raw_of_fraction(f)})

    def _colour(self, h: Optional[int] = None, s: Optional[int] = None, v: Optional[int] = None):
        d = self.device
        colour, mode, power = d.colour_dp(), d.mode_dp(), d.power_dps()[0]
        cur = catalog.parse_hsv(self.home.dps(d.id).get(colour.id)) or (0, 1000, 1000)
        value = catalog.hsv_value(cur[0] if h is None else h, cur[1] if s is None else s, cur[2] if v is None else v)
        dps = {colour.id: value, power.id: True}
        if mode is not None:
            dps[mode.id] = "colour"
        self._set(dps)

    def _switches(self) -> Adw.PreferencesGroup:
        d = self.device
        every = d.all_power_dps()
        g = Adw.PreferencesGroup()
        self.switch_group = g
        self.switch_rows = {}
        self.pulse_rows = {}
        for dp in every:
            row = Adw.SwitchRow(use_markup=False)
            row.connect("notify::active", lambda r, *_, dp=dp: None if self._quiet
                        else self._set({dp.id: r.get_active()}))
            g.add(row)
            self.switch_rows[dp.id] = row
            self.updaters.append(lambda dps, row=row, dp=dp: row.set_active(dps.get(dp.id) is True))
            # derrière un télérupteur : un bouton à la place de l'interrupteur (l'état ne dit rien de la lampe)
            pulse = Adw.ActionRow(use_markup=False, subtitle=tiles.pulse_tip())
            btn = Gtk.Button(label=tr("Basculer"), valign=Gtk.Align.CENTER)
            btn.connect("clicked", lambda _b, dp=dp: self._set({dp.id: True}))
            pulse.add_suffix(btn)
            pulse.set_activatable_widget(btn)
            g.add(pulse)
            self.pulse_rows[dp.id] = pulse
        if len(every) > 1:
            names = Adw.ExpanderRow(title=tr("Nommer les touches"),
                                    subtitle=tr("Par exemple « Plafonnier » et « Applique »"))
            for i in range(len(every)):
                e = Adw.EntryRow(title=tr("Touche {n}").format(n=i + 1))
                current = settings["outlet_names"].get(d.id, []) if isinstance(settings["outlet_names"], dict) else []
                if i < len(current) and isinstance(current[i], str):
                    e.set_text(current[i])
                e.connect("changed", lambda e, i=i: self._outlet_name(i, e.get_text()))
                names.add_row(e)
            g.add(names)
            # interrupteur à un bouton déclaré avec deux touches (Aqara de Tof) : la touche fantôme est écartée
            used = Adw.ExpanderRow(title=tr("Touches utilisées"),
                                   subtitle=tr("Coupez une touche qui n'a rien derrière : elle quitte la tuile, "
                                               "les groupes, « Tout allumer » et Mentor"))
            self.used_rows = {}
            for i, dp in enumerate(every):
                r = Adw.SwitchRow(title=tr("Touche {n}").format(n=i + 1))
                r.connect("notify::active", lambda r, *_, dp=dp: None if self._quiet else self._set_used(dp.id, r))
                used.add_row(r)
                self.used_rows[dp.id] = r
            g.add(used)
        self.impulse_rows = {}
        if d.kind == "switch":
            imp = Adw.ExpanderRow(title=tr("Derrière un télérupteur"),
                                  subtitle=tr("La touche n'envoie qu'une impulsion : « allumer » et « éteindre » "
                                              "font changer la lampe d'état ; exclue de « Tout allumer »"))
            for i, dp in enumerate(every):
                r = Adw.SwitchRow(use_markup=False)
                r.connect("notify::active", lambda r, *_, dp=dp: None if self._quiet else self._set_impulse(dp.id, r))
                imp.add_row(r)
                self.impulse_rows[dp.id] = r
            g.add(imp)
        self._sync_switches()
        return g

    def _sync_switches(self):
        d = self.device
        outs, every = d.power_dps(), d.all_power_dps()
        kept = {x.id for x in outs}
        self.switch_group.set_title(tr("Touches") if len(outs) > 1 else tr("Commande"))
        single = tr("Allumée") if d.kind in ("plug", "light") else tr("Allumé")
        for i, dp in enumerate(every):
            row, pulse = self.switch_rows[dp.id], self.pulse_rows[dp.id]
            impulse = d.is_impulse(dp.id)
            row.set_visible(dp.id in kept and not impulse)
            pulse.set_visible(dp.id in kept and impulse)
            title = texts.outlet_name(d, i, full=True) if len(outs) > 1 else tr("Télérupteur")
            row.set_title(texts.outlet_name(d, i, full=True) if len(outs) > 1 else single)
            pulse.set_title(title)
            imp = self.impulse_rows.get(dp.id)
            if imp is not None:
                imp.set_visible(dp.id in kept)
                imp.set_title(texts.outlet_name(d, i, full=True) if len(outs) > 1 else tr("Touche"))
        quiet, self._quiet = self._quiet, True
        for dp_id, r in self.impulse_rows.items():
            r.set_active(d.is_impulse(dp_id))
        for dp_id, r in getattr(self, "used_rows", {}).items():
            r.set_active(dp_id in kept)
            r.set_sensitive(not (dp_id in kept and len(kept) == 1))     # la dernière touche reste
        self._quiet = quiet

    def _set_impulse(self, dp_id: str, row):
        value = settings["impulse_outlets"]
        allv = dict(value) if isinstance(value, dict) else {}
        ids = [x for x in allv.get(self.device.id, []) if isinstance(x, str) and x != dp_id]
        if row.get_active():
            ids.append(dp_id)
        if ids:
            allv[self.device.id] = ids
        else:
            allv.pop(self.device.id, None)
        settings["impulse_outlets"] = allv
        self._sync_switches()
        self.refresh()

    def _set_used(self, dp_id: str, row):
        value = settings["unused_outlets"]
        allv = dict(value) if isinstance(value, dict) else {}
        ids = [x for x in allv.get(self.device.id, []) if isinstance(x, str) and x != dp_id]
        if not row.get_active():
            ids.append(dp_id)
        every = [x.id for x in self.device.all_power_dps()]
        if all(x in ids for x in every):                        # jamais toutes : on garde celle-ci
            ids.remove(dp_id)
        if ids:
            allv[self.device.id] = ids
        else:
            allv.pop(self.device.id, None)
        settings["unused_outlets"] = allv
        self._sync_switches()

    def _outlet_name(self, index: int, text: str):
        names = dict(settings["outlet_names"]) if isinstance(settings["outlet_names"], dict) else {}
        lst = list(names.get(self.device.id, []))
        while len(lst) <= index:
            lst.append("")
        lst[index] = text.strip()
        names[self.device.id] = lst
        settings["outlet_names"] = names
        self.win.refresh_tiles(self.device.id)
        self._sync_switches()

    def _plug(self) -> Adw.PreferencesGroup:
        d = self.device
        g = self._switches()
        g.set_title(tr("Prise"))
        for codes, title, digits, unit in (
                (("cur_power",), tr("Puissance"), 1, "W"), (("cur_voltage",), tr("Tension"), 1, "V"),
                (("cur_current",), tr("Courant"), 0, "mA"), (("add_ele",), tr("Consommation totale"), 2, "kWh")):
            if d.dp_of(*codes) is None:
                continue
            row = Adw.ActionRow(title=title)
            lab = Gtk.Label(css_classes=["numeric"])
            row.add_suffix(lab)
            g.add(row)
            self.updaters.append(lambda dps, lab=lab, codes=codes, digits=digits, unit=unit: lab.set_label(
                f"{texts.number(d.number(dps, *codes), digits)} {unit}"))
        return g

    def _siren(self) -> Adw.PreferencesGroup:
        d = self.device
        g = Adw.PreferencesGroup(title=tr("Sirène"))
        sw = d.dp_of("alarm_switch")
        if sw is not None:
            row = Adw.SwitchRow(title=tr("Faire sonner"), subtitle=tr("Pour l'essayer, ou l'arrêter"))
            row.connect("notify::active", lambda r, *_: None if self._quiet else self._set({sw.id: r.get_active()}))
            g.add(row)
            self.updaters.append(lambda dps: row.set_active(dps.get(sw.id) is True))
        vol = d.dp_of("alarm_volume")
        if vol is not None and vol.range:
            labels = {"mute": tr("Muette"), "low": tr("Faible"), "middle": tr("Moyen"), "high": tr("Fort")}
            combo = combo_row(tr("Volume"), [labels.get(v, v) for v in vol.range])
            combo.connect("notify::selected", lambda r, *_: None if self._quiet
                          else self._set({vol.id: vol.range[r.get_selected()]}))
            g.add(combo)
            self.updaters.append(lambda dps: combo.set_selected(vol.range.index(dps[vol.id]))
                                 if dps.get(vol.id) in vol.range else None)
        return g

    def _events(self) -> Optional[Adw.PreferencesGroup]:
        if self.device.kind not in ("button", "sos"):
            return None
        g = Adw.PreferencesGroup(title=tr("Dernier appui"))
        row = Adw.ActionRow(title=tr("Aucun appui depuis l'ouverture d'Euryclée"))
        g.add(row)

        def upd(_dps):
            ev = self.home.events.get(self.device.id)
            if ev:
                row.set_title(texts.event_text(ev[1], ev[0], self.device.dp_of(ev[0])))
                row.set_subtitle(texts.ago(ev[2]))
        self.updaters.append(upd)
        return g

    def _cloud_group(self) -> Optional[Adw.PreferencesGroup]:
        """Scènes et automatisations de Smart Life qui citent cet appareil (déclencheur ou action) : onglet Scènes
        (cloud) activé seulement ; tenu à jour à chaque lecture de l'onglet."""
        sp = self.win.scenes_page
        if sp is None:
            return None
        g = Adw.PreferencesGroup(title=tr("Scènes et automatisations"),
                                 description=tr("Celles de Smart Life qui citent cet appareil (par le cloud de Tuya)"))
        self._cloud_rows: list = []
        sp.listeners.append(self._fill_cloud)
        self._cloud_parent = g
        self._fill_cloud()
        return g

    def _fill_cloud(self):
        g, sp = self._cloud_parent, self.win.scenes_page
        for row in self._cloud_rows:
            g.remove(row)
        self._cloud_rows = []
        items = sp.linked(self.device.id) if sp is not None else []
        for s, triggers, actions in items:
            lines = []
            for links, label in ((triggers, tr("Quand : {what}")), (actions, tr("Fait : {what}"))):
                texts_ = list(dict.fromkeys(texts.cloud_link_text(self.device, x) for x in links))   # sans doublon
                if texts_:
                    lines.append(label.format(what=", ".join(texts_)))
            if s.automation:
                row = Adw.SwitchRow(active=s.enabled)
                row.set_use_markup(False)
                row.set_title(shown(s.name))
                row.set_subtitle("\n".join(lines))
                row.connect("notify::active", lambda r, *_, s=s: sp.toggle(s, r))
            else:
                row = Adw.ActionRow()
                row.set_use_markup(False)
                row.set_title(shown(s.name))
                row.set_subtitle("\n".join(lines))
                b = Gtk.Button(label=tr("Lancer"), valign=Gtk.Align.CENTER, css_classes=["pill", "eu-small-pill"])
                b.connect("clicked", lambda b, s=s: sp.run(s, b))
                row.add_suffix(b)
            g.add(row)
            self._cloud_rows.append(row)
        g.set_visible(bool(items))

    def _enum_row(self, dp: catalog.Dp, title: str, labels: dict, subtitle: str = "") -> Adw.ComboRow:
        """Choix d'un point de données Enum ; valeur inconnue de nous montrée telle quelle."""
        combo = combo_row(title, [labels.get(v, v) for v in dp.range])
        if subtitle:
            combo.set_subtitle(subtitle)
        combo.connect("notify::selected", lambda r, *_: None if self._quiet
                      else self._set({dp.id: dp.range[r.get_selected()]}))
        self.updaters.append(lambda dps: combo.set_selected(dp.range.index(dps[dp.id]))
                             if dps.get(dp.id) in dp.range else None)
        return combo

    def _bool_row(self, dp: catalog.Dp, title: str, subtitle: str = "") -> Adw.SwitchRow:
        row = Adw.SwitchRow(title=title, subtitle=subtitle)
        row.connect("notify::active", lambda r, *_: None if self._quiet else self._set({dp.id: r.get_active()}))
        self.updaters.append(lambda dps: row.set_active(dps.get(dp.id) is True))
        return row

    def _device_settings(self) -> Optional[Adw.PreferencesGroup]:
        """Réglages enregistrés DANS l'appareil (voyant, état après une coupure, verrouillage) : seulement ceux
        que son devices.json déclare — un wizard relancé en « DP Instruction » en montre souvent davantage."""
        d = self.device
        rows = []
        mode = d.dp_of("light_mode")
        if mode is not None and mode.type == "Enum" and mode.range:
            rows.append(self._enum_row(mode, tr("Voyant"), {
                "none": tr("Toujours éteint"), "relay": tr("Suit la lumière"),
                "pos": tr("Repère dans le noir")}))
        light = d.dp_of("switch_backlight", "backlight_switch", "Indicatorlight", "indicator_light")
        if light is not None and light.type == "Boolean":
            rows.append(self._bool_row(light, tr("Voyant allumé")))
        relay = d.dp_of("relay_status", "power_on_state")
        if relay is not None and relay.type == "Enum" and relay.range:
            rows.append(self._enum_row(relay, tr("Après une coupure de courant"), {
                "power_off": tr("Éteint"), "off": tr("Éteint"), "0": tr("Éteint"),
                "power_on": tr("Allumé"), "on": tr("Allumé"), "1": tr("Allumé"),
                "last": tr("Comme avant"), "memory": tr("Comme avant"), "2": tr("Comme avant")}))
        lock = d.dp_of("child_lock")
        if lock is not None and lock.type == "Boolean":
            rows.append(self._bool_row(lock, tr("Verrouillage enfant"),
                                       tr("Les touches de l'appareil ne répondent plus")))
        if not rows:
            return None
        g = Adw.PreferencesGroup(title=tr("Réglages de l'appareil"))
        if mode is not None and rows:          # sous-titre de la ligne : la valeur choisie était tronquée
            g.set_description(tr("« Repère dans le noir » : voyant allumé quand la lumière est éteinte"))
        for row in rows:
            g.add(row)
        return g

    def _settings_group(self) -> Adw.PreferencesGroup:
        d = self.device
        g = Adw.PreferencesGroup(title=tr("Dans Euryclée"))
        name = Adw.EntryRow(title=tr("Nom"))
        name.set_text(texts.name_of(d))
        name.set_show_apply_button(True)
        name.connect("apply", lambda e: self.win.rename(d, e.get_text()))
        g.add(name)
        hidden = Adw.SwitchRow(title=tr("Masquer la tuile"),
                               subtitle=tr("Elle reste joignable ; Préférences → Appareils pour la revoir"))
        hidden.set_active(d.id in settings["hidden"])
        if settings["show_hidden"]:
            hidden.set_subtitle(tr("Les tuiles masquées sont affichées en ce moment : Préférences → Appareils → "
                                   "« Afficher les tuiles masquées »"))
        hidden.connect("notify::active", lambda r, *_: self.win.set_hidden(d, r.get_active()))
        g.add(hidden)
        return g

    def _info(self) -> Adw.PreferencesGroup:
        d = self.device
        g = Adw.PreferencesGroup(title=tr("Informations"))
        rows = [(tr("Modèle"), d.product or "—"), (tr("Catégorie Tuya"), d.category or "—"),
                (tr("Identifiant"), d.id)]
        if d.is_sub:
            root = self.home.root_of(d.id)
            rows.append((tr("Passerelle"), texts.name_of(root) if root else d.parent))
        for title, value in rows:
            r = plain(Adw.ActionRow(subtitle_selectable=True), title)
            r.set_subtitle(shown(value))
            r.add_css_class("property")
            g.add(r)
        self.link_row = Adw.ActionRow(title=tr("Connexion"))
        self.link_row.add_css_class("property")
        g.add(self.link_row)
        self.seen_row = Adw.ActionRow(title=tr("Dernières nouvelles"))
        self.seen_row.add_css_class("property")
        g.add(self.seen_row)
        bat = d.battery_dp() or d.dp_of("battery_state")
        if bat is not None:
            self.bat_row = Adw.ActionRow(title=tr("Batterie"))
            self.bat_row.add_css_class("property")
            g.add(self.bat_row)
        return g

    def _raw(self) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup()
        self.raw = Adw.ExpanderRow(title=tr("Points de données"),
                                   subtitle=tr("Les valeurs brutes envoyées par l'appareil"))
        self.raw_rows: dict[str, Adw.ActionRow] = {}
        for dp in sorted(self.device.dps.values(), key=lambda x: int(x.id) if x.id.isdigit() else 0):
            r = Adw.ActionRow(title=f"{dp.id} · {dp.code}", subtitle=dp.type)
            r.set_use_markup(False)
            lab = Gtk.Label(css_classes=["dim-label", "numeric"], selectable=True, wrap=True, max_width_chars=24)
            r.add_suffix(lab)
            r._value = lab
            self.raw.add_row(r)
            self.raw_rows[dp.id] = r
        g.add(self.raw)
        return g

    # ------------------------------------------------ mise à jour
    def refresh(self):
        d = self.device
        dps = self.home.dps(d.id)
        online = self.home.is_online(d.id)
        text, mood = texts.status(d, dps, online, self.home.events.get(d.id))
        self.state_label.set_label(text)
        for m in ("on", "off", "alarm", "warn", "idle", "offline", "unknown"):
            self.bubble.remove_css_class(m)
        self.bubble.add_css_class(mood)
        self._quiet = True
        try:
            for fn in self.updaters:
                fn(dps)
        finally:
            self._quiet = False
        root = self.home.root_of(d.id)
        status = self.home.links.get(root.id, ("", ""))[0] if root else ""
        link = texts.link_text(status) if status else "—"
        if root is not None and root.ip:
            link += f" · {root.ip}"
        if d.is_sub and online is False and status == "online":
            link = tr("Hors ligne (la passerelle ne le voit plus)")
        self.link_row.set_subtitle(link)
        seen = self.home.seen.get(d.id, 0)
        self.seen_row.set_subtitle(texts.ago(seen) if seen else tr("Aucune depuis l'import"))
        if hasattr(self, "bat_row"):
            pct = d.battery(dps)
            self.bat_row.set_subtitle(f"{pct} %" if pct is not None else "—")
        for dp_id, r in self.raw_rows.items():
            dp = d.dps[dp_id]
            r._value.set_label(catalog.describe_dp_value(dp, dps[dp_id]) if dp_id in dps else "—")
