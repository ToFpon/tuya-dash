"""Onglet « Aspirateur » : aspirateurs robots Xiaomi en local (backend/vacuum.py, miIO). Présent seulement si
xiaomi.json en contient (Préférences → Appareils → Aspirateurs Xiaomi). Une carte par aspirateur : état, pile,
Nettoyer / Arrêter / Retour à la base / Localiser, aspiration, serpillière, station, entretien, nettoyages."""

from __future__ import annotations

import os
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..backend import vacuum as vb  # noqa: E402
from ..i18n import ntr, tr  # noqa: E402
from .common import combo_row, shown, toast  # noqa: E402

ICON = "euryclee-vacuum"


def status_text(code) -> str:
    return {
        1: tr("Aspire"), 2: tr("En attente"), 3: tr("En pause"), 4: tr("Erreur"), 5: tr("Retour à la base"),
        6: tr("En charge"), 7: tr("Lave le sol"), 8: tr("Sèche la serpillière"), 9: tr("Lave la serpillière"),
        10: tr("Va laver la serpillière"), 11: tr("Cartographie"), 12: tr("Aspire et lave"),
        13: tr("Chargé"), 14: tr("Mise à jour"), 19: tr("Vérifie l'eau"), 21: tr("Lavage en pause"),
        22: tr("Vide le bac"), 23: tr("Nettoyage à distance"),
    }.get(code, tr("État {code}").format(code=code) if code is not None else tr("Pas encore de nouvelles"))


def suction_labels() -> list[str]:
    return [tr("Silencieux"), tr("Standard"), tr("Fort"), tr("Turbo")]


def mop_labels() -> list[str]:
    return [tr("Faible"), tr("Moyen"), tr("Élevé")]


def duration(minutes) -> str:
    if not isinstance(minutes, int) or minutes < 0:
        return "—"
    if minutes < 60:
        return tr("{n} min").format(n=minutes)
    return tr("{h} h {m:02d}").format(h=minutes // 60, m=minutes % 60)


class VacuumCard(Gtk.Box):
    def __init__(self, page: "VacuumPage", config: vb.VacuumConfig):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.page, self.config = page, config
        self.spec = vb.MODELS[config.model]
        self._quiet = False
        self.state = vb.VacuumState()

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, halign=Gtk.Align.CENTER)
        self.art = Gtk.Image(icon_name=ICON, pixel_size=120, css_classes=["eu-art"])
        head.append(self.art)
        name = Gtk.Label(label=config.name, css_classes=["title-2"], wrap=True)
        head.append(name)
        self.status = Gtk.Label(css_classes=["title-4"], wrap=True, justify=Gtk.Justification.CENTER)
        head.append(self.status)
        self.sub = Gtk.Label(css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.CENTER)
        head.append(self.sub)
        self.append(head)

        buttons = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, halign=Gtk.Align.CENTER, column_spacing=8,
                              row_spacing=8, max_children_per_line=4, homogeneous=True)
        self.buttons = {}
        for name_, label, icon, classes in (
                ("start", tr("Nettoyer"), "media-playback-start-symbolic", ["suggested-action"]),
                ("stop", tr("Pause"), "media-playback-pause-symbolic", []),
                ("dock", tr("Retour à la base"), "go-home-symbolic", []),
                ("locate", tr("Localiser"), "find-location-symbolic", [])):
            b = Gtk.Button(css_classes=["pill"] + classes)
            box = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
            box.append(Gtk.Image(icon_name=icon))
            box.append(Gtk.Label(label=label))
            b.set_child(box)
            b.connect("clicked", lambda b, n=name_: self.page.command(self, "action", n))
            buttons.append(b)
            self.buttons[name_] = b
        self.append(buttons)
        from .vacuum_map import MapSection
        self.map_section = MapSection(page, self)
        self.append(self.map_section)

        settings_g = Adw.PreferencesGroup(title=tr("Réglages"))
        self.suction = combo_row(tr("Aspiration"), suction_labels())
        self.suction.connect("notify::selected", lambda r, *_: None if self._quiet else self.page.command(
            self, "set", ("suction", self.spec["suction"][r.get_selected()])))
        settings_g.add(self.suction)
        self.mop = combo_row(tr("Débit d'eau de la serpillière"), mop_labels())
        self.mop.connect("notify::selected", lambda r, *_: None if self._quiet else self.page.command(
            self, "set", ("mop_mode", self.spec["mop_mode"][r.get_selected()])))
        settings_g.add(self.mop)
        self.lock = Adw.SwitchRow(title=tr("Verrouillage enfant"),
                                  subtitle=tr("Les boutons de l'aspirateur ne répondent plus"))
        self.lock.connect("notify::active", lambda r, *_: None if self._quiet else self.page.command(
            self, "set", ("child_lock", 1 if r.get_active() else 0)))
        settings_g.add(self.lock)
        # volume de la voix (7.1, 0-100 %) : envoyé 400 ms après le dernier mouvement, jamais bousculé pendant
        # qu'on le tient (même règle que les curseurs des détails)
        self.volume_row = Adw.ActionRow(title=tr("Volume de la voix"))
        self.volume = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, hexpand=True, width_request=200,
                                valign=Gtk.Align.CENTER, draw_value=False,
                                adjustment=Gtk.Adjustment(lower=0, upper=100, step_increment=5, page_increment=10))
        self.volume_lab = Gtk.Label(css_classes=["numeric", "dim-label"], width_chars=5, xalign=1)
        self.volume.connect("value-changed", self._volume_moved)
        self.volume_row.add_suffix(self.volume)
        self.volume_row.add_suffix(self.volume_lab)
        self._volume_timer = 0
        settings_g.add(self.volume_row)
        self.append(settings_g)

        station = Adw.PreferencesGroup(title=tr("Station"))
        self.station: dict[str, Gtk.Button] = {}
        for name_, title in (("empty_dust", tr("Vider le bac à poussière")), ("wash_mop", tr("Laver la serpillière")),
                             ("dry", tr("Sécher la serpillière"))):
            row = Adw.ActionRow(title=title)
            b = Gtk.Button(label=tr("Lancer"), valign=Gtk.Align.CENTER, css_classes=["pill", "eu-small-pill"])
            b.connect("clicked", lambda b, n=name_: self.page.command(
                self, "action", vb.station_action(self.spec, n, vb.station_button(
                    self.spec, n, self.state.values.get("status")))))
            row.add_suffix(b)
            row.set_activatable_widget(b)
            station.add(row)
            self.station[name_] = b
        self.append(station)

        care = Adw.PreferencesGroup(title=tr("Entretien"), description=tr("Durée de vie restante des pièces"))
        self.levels = {}
        for key, title in (("brush_main", tr("Brosse principale")), ("brush_side", tr("Brosse latérale")),
                           ("filter", tr("Filtre")), ("mop", tr("Serpillière"))):
            row = Adw.ActionRow(title=title)
            bar = Gtk.LevelBar(min_value=0, max_value=100, valign=Gtk.Align.CENTER, width_request=120)
            bar.add_offset_value("low", 15)
            bar.add_offset_value("high", 30)
            lab = Gtk.Label(css_classes=["numeric", "dim-label"], width_chars=5, xalign=1)
            row.add_suffix(bar)
            row.add_suffix(lab)
            care.add(row)
            self.levels[key] = (row, bar, lab)
        self.append(care)

        logs = Adw.PreferencesGroup(title=tr("Nettoyages"))
        self.last_row = Adw.ActionRow(title=tr("Dernier nettoyage"))
        self.last_lab = Gtk.Label(css_classes=["numeric"])
        self.last_row.add_suffix(self.last_lab)
        logs.add(self.last_row)
        self.total_row = Adw.ActionRow(title=tr("Depuis la mise en service"))
        self.total_lab = Gtk.Label(css_classes=["numeric"])
        self.total_row.add_suffix(self.total_lab)
        logs.add(self.total_row)
        self.append(logs)
        self.update(self.state)

    def _volume_moved(self, scale):
        val = int(round(scale.get_value()))
        self.volume_lab.set_label(f"{val} %")
        if self._quiet:
            return
        if self._volume_timer:
            GLib.source_remove(self._volume_timer)
        self._volume_timer = GLib.timeout_add(400, self._send_volume)

    def _send_volume(self):
        self._volume_timer = 0
        self.page.command(self, "set", ("volume", int(round(self.volume.get_value()))))
        return False

    def update(self, state: vb.VacuumState):
        self.state = state
        v = state.values
        self._quiet = True
        try:
            if state.online is False:
                self.status.set_label(tr("Injoignable"))
                self.sub.set_label(tr("Le token est refusé : récupérez-le de nouveau") if state.error == "token"
                                   else tr("Vérifiez qu'il est allumé et que son adresse ({ip}) n'a pas changé")
                                   .format(ip=self.config.ip))
                self.art.add_css_class("offline")
            else:
                self.art.remove_css_class("offline")
                code = v.get("status")
                text = status_text(code)
                if code == 4 and v.get("fault"):
                    text = tr("Erreur n° {n}").format(n=v["fault"])
                self.status.set_label(text)
                bat = v.get("battery")
                self.sub.set_label(tr("Batterie {pct} %").format(pct=bat) if isinstance(bat, int) else "")
            online = state.online is True
            for b in self.buttons.values():
                b.set_sensitive(online)
            for name_, b in self.station.items():
                b.set_sensitive(online)
                mode = vb.station_button(self.spec, name_, v.get("status"))
                b.set_label({"stop": tr("Arrêter"), "resume": tr("Reprendre")}.get(mode, tr("Lancer")))
                if mode == "stop":
                    b.add_css_class("destructive-action")
                else:
                    b.remove_css_class("destructive-action")
            for row, key, values in ((self.suction, "suction", self.spec["suction"]),
                                     (self.mop, "mop_mode", self.spec["mop_mode"])):
                row.set_sensitive(online and key in v)
                if v.get(key) in values:
                    row.set_selected(values.index(v[key]))
            self.mop.set_visible(v.get("waterbox", 1) != 0 or "mop_mode" in v)
            self.lock.set_sensitive(online and "child_lock" in v)
            self.lock.set_active(v.get("child_lock") == 1)
            self.volume_row.set_visible(isinstance(v.get("volume"), int))
            self.volume_row.set_sensitive(online)
            if isinstance(v.get("volume"), int) and not self._volume_timer:
                self.volume.set_value(max(0, min(100, v["volume"])))
                self.volume_lab.set_label(f"{max(0, min(100, v['volume']))} %")
            for key, (row, bar, lab) in self.levels.items():
                val = v.get(key)
                row.set_visible(isinstance(val, int))
                if isinstance(val, int):
                    bar.set_value(max(0, min(100, val)))
                    lab.set_label(f"{val} %")
            self.last_lab.set_label(duration(v.get("clean_time")))
            count, total = v.get("total_count"), v.get("total_time")
            if isinstance(count, int) and isinstance(total, int):
                self.total_lab.set_label(ntr("{n} nettoyage", "{n} nettoyages", count).format(n=count)
                                         + " · " + duration(total))
            else:
                self.total_lab.set_label("—")
        finally:
            self._quiet = False
        section = getattr(self, "map_section", None)
        if section is not None:
            section._sync()                  # « Nettoyer les pièces » grisé si l'aspirateur ne répond pas
            section.state_changed(state.values.get("status"))


class VacuumPage(Gtk.ScrolledWindow):
    def __init__(self, win):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.win = win
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=36, margin_top=24, margin_bottom=24,
                           margin_start=12, margin_end=12)
        self.set_child(Adw.Clamp(maximum_size=640, child=self.box))
        self.cards: dict[str, VacuumCard] = {}
        self.links: dict[str, vb.VacuumLink] = {}
        self.cloud = None                # compte Xiaomi (carte), ouvert à la demande
        self.login_dialog = None
        self.reload()

    def reload(self):
        self.stop()
        for card in list(self.cards.values()):
            self.box.remove(card)
        self.cards = {}
        port = int(os.environ.get("EURYCLEE_MIIO_PORT") or vb.miio.PORT)      # tests et captures
        for c in vb.load_configs():
            if not vb.supported(c.model):
                continue
            card = VacuumCard(self, c)
            self.box.append(card)
            self.cards[c.id] = card
            link = vb.VacuumLink(c, self._post, self._done, port=port)
            self.links[c.id] = link
            link.start()

    def stop(self):
        for link in self.links.values():
            link.stop()
        self.links = {}
        for card in self.cards.values():
            section = getattr(card, "map_section", None)
            if section is not None:
                section.stop_live()          # suivi en direct de la carte arrêté avec le reste

    def _post(self, vac_id: str, state: vb.VacuumState):
        GLib.idle_add(lambda: (self._apply(vac_id, state), False)[1])

    def _apply(self, vac_id, state):
        card = self.cards.get(vac_id)
        if card is not None:
            card.update(state)

    def _done(self, vac_id, name, ok, err):
        def show():
            card = self.cards.get(vac_id)
            if card is not None and not ok:
                toast(card, tr("« {name} » n'a pas répondu à la commande").format(name=shown(card.config.name)))
                card.update(card.state)                  # remet les réglages comme avant
            elif card is not None and name == "rooms":
                toast(card, tr("Nettoyage des pièces lancé"))
            elif card is not None and name == "zones":
                toast(card, tr("Nettoyage des zones lancé"))
            elif card is not None and name == "cleanset":
                toast(card, tr("Réglages des pièces enregistrés dans l'aspirateur"))
            elif card is not None and name in ("rename", "merge", "split", "restricted"):
                section = getattr(card, "map_section", None)
                if section is not None:
                    section.edited(name)
            return False
        GLib.idle_add(show)

    def command(self, card: VacuumCard, kind: str, arg):
        link = self.links.get(card.config.id)
        if link is None:
            return
        if kind == "action":
            link.action(arg)
        elif kind == "rooms":
            link.clean_rooms(arg)
        elif kind == "zones":
            link.clean_zones(arg)
        elif kind == "cleanset":
            link.save_cleanset(arg)
        elif kind == "mapedit":
            link.edit_map(*arg)
        else:
            link.set(*arg)

    def card(self, vac_id: str) -> Optional[VacuumCard]:
        return self.cards.get(vac_id)


class AddVacuumDialog:
    """Ajouter un aspirateur Xiaomi : nom, adresse IP, token, modèle — ou la sortie de « Xiaomi Cloud Tokens
    Extractor » collée d'un coup. `on_saved()` après l'enregistrement."""

    def __init__(self, parent, on_saved):
        from .common import DialogWindow
        self.on_saved = on_saved
        self.win = DialogWindow(title=tr("Ajouter un aspirateur Xiaomi"), content_width=520, content_height=560,
                                transient_for=parent)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=tr("Annuler"))
        cancel.connect("clicked", lambda *_: self.win.close())
        header.pack_start(cancel)
        self.add_button = Gtk.Button(label=tr("Ajouter"), css_classes=["suggested-action"])
        self.add_button.connect("clicked", lambda *_: self.save())
        header.pack_end(self.add_button)
        view.add_top_bar(header)
        self.toasts = Adw.ToastOverlay()
        self.win.toast_overlay = self.toasts
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(description=tr(
            "Le token se récupère une fois avec votre compte Xiaomi, par exemple avec « Xiaomi Cloud Tokens "
            "Extractor ». Ensuite, tout passe en local. Donnez à l'aspirateur une adresse IP fixe dans votre box."))
        paste = Adw.ActionRow(title=tr("Coller la sortie de l'extracteur"),
                              subtitle=tr("Les lignes NAME, IP, TOKEN et MODEL remplissent les champs"))
        pb = Gtk.Button(icon_name="edit-paste-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                        tooltip_text=tr("Coller"))
        pb.connect("clicked", lambda *_: self.paste())
        paste.add_suffix(pb)
        paste.set_activatable_widget(pb)
        g.add(paste)
        self.name = Adw.EntryRow(title=tr("Nom"))
        self.ip = Adw.EntryRow(title=tr("Adresse IP"))
        self.token = Adw.PasswordEntryRow(title=tr("Token (32 caractères)"))
        self.model = Adw.EntryRow(title=tr("Modèle"))
        self.model.set_text("xiaomi.vacuum.c102gl")
        for row in (self.name, self.ip, self.token, self.model):
            g.add(row)
        page.add(g)
        self.error = Gtk.Label(css_classes=["error"], wrap=True, margin_start=12, margin_end=12)
        page.add(Adw.PreferencesGroup())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(page)
        box.append(self.error)
        page.set_vexpand(True)
        self.toasts.set_child(box)
        view.set_content(self.toasts)
        self.win.set_child(view)

    def present(self):
        self.win.present()

    def fill(self, text: str):
        found = vb.parse_extractor(text)
        for key, row in (("name", self.name), ("ip", self.ip), ("token", self.token), ("model", self.model)):
            if key in found:
                row.set_text(found[key])
        if not found:
            self.error.set_label(tr("Aucune ligne NAME, IP, TOKEN ou MODEL dans le presse-papiers"))
        else:
            self.error.set_label("")

    def paste(self):
        clip = self.win.get_clipboard()

        def done(c, res):
            try:
                text = c.read_text_finish(res)
            except GLib.Error:
                text = None
            self.fill(text or "")
        clip.read_text_async(None, done)

    def save(self) -> bool:
        c = vb.VacuumConfig(self.name.get_text().strip(), self.ip.get_text().strip(),
                            self.token.get_text().strip().lower(), self.model.get_text().strip())
        problem = vb.check_config(c)
        if problem:
            self.error.set_label({
                "name": tr("Donnez-lui un nom"),
                "ip": tr("Adresse IP invalide (par exemple 192.168.0.40)"),
                "token": tr("Le token fait 32 caractères (chiffres et lettres de a à f)"),
                "model": tr("Modèle pas encore pris en charge : seul le Xiaomi X20+ (xiaomi.vacuum.c102gl) l'est"),
            }[problem])
            return False
        configs = [x for x in vb.load_configs() if x.ip != c.ip]
        vb.save_configs(configs + [c])
        self.win.close()
        self.on_saved()
        return True
