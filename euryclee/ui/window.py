"""Fenêtre d'Euryclée : un onglet par catégorie (Lumières, Interrupteurs, Prises, Capteurs, Sécurité, Boutons,
Autres — seulement ceux qui ont des appareils), une grille de tuiles par onglet, l'état des connexions dans
l'en-tête. Sans appareils importés : page d'accueil pour choisir le devices.json de tinytuya."""

from __future__ import annotations

import os
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from .. import APP_ID, features  # noqa: E402
from ..backend import catalog, store  # noqa: E402
from ..backend.home import Home  # noqa: E402
from ..i18n import ntr, tr  # noqa: E402
from ..settings import settings  # noqa: E402
from . import texts  # noqa: E402
from .common import alert, clear_box, shown, toast  # noqa: E402
from .tiles import Tile  # noqa: E402

SECTIONS = {
    "sensors": [("contact", lambda: tr("Portes et fenêtres")), ("climate", lambda: tr("Température et humidité")),
                ("motion", lambda: tr("Mouvement")), (None, lambda: tr("Autres capteurs"))],
    "security": [("smoke", lambda: tr("Fumée")), ("siren", lambda: tr("Sirènes")),
                 ("sos", lambda: tr("Télécommandes d'alarme")), (None, lambda: tr("Autres"))],
}
POWER_TABS = ("lights", "switches", "plugs")
TICK_S = 30                     # « il y a 3 minutes » tenu à jour


def _post(fn):
    GLib.idle_add(lambda: (fn(), False)[1])


class TabPage(Gtk.ScrolledWindow):
    def __init__(self, win, tab: str):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        self.tab = tab
        clamp = Adw.Clamp(maximum_size=1400, tightening_threshold=1000)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18, margin_bottom=24,
                           margin_start=18, margin_end=18)
        clamp.set_child(self.box)
        self.set_child(clamp)
        head = Gtk.Box(spacing=8)
        self.summary = Gtk.Label(xalign=0, hexpand=True, css_classes=["title-4"], wrap=True)
        head.append(self.summary)
        self.all_on = self.all_off = None
        if tab in POWER_TABS:
            self.all_on = Gtk.Button(label=tr("Tout allumer"), css_classes=["pill", "eu-small-pill"])
            self.all_on.connect("clicked", lambda *_: win.tab_power(tab, True))
            self.all_off = Gtk.Button(label=tr("Tout éteindre"), css_classes=["pill", "eu-small-pill"])
            self.all_off.connect("clicked", lambda *_: win.tab_power(tab, False))
            head.append(self.all_on)
            head.append(self.all_off)
        if tab == "groups":
            add = Gtk.Button(css_classes=["pill", "eu-small-pill"])
            add.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label=tr("Nouveau groupe…")))
            add.connect("clicked", lambda *_: win.new_group())
            head.append(add)
            self.add_group = add
        self.box.append(head)
        self.flows: list[Gtk.FlowBox] = []
        self.titles: list[Gtk.Label] = []
        self.tiles: dict[str, Tile] = {}
        self.group_tiles: dict = {}                  # id du groupe → GroupTile (onglet Groupes)
        self.empty = Adw.StatusPage(icon_name="system-search-symbolic", title=tr("Aucun résultat"),
                                    description=tr("Essayez un autre mot"), vexpand=True, visible=False)
        self.box.append(self.empty)
        self.no_group = None
        if tab == "groups":                          # c'est ici qu'on crée le premier groupe
            self.no_group = Adw.StatusPage(icon_name="euryclee-group-symbolic", title=tr("Aucun groupe"),
                                           description=tr("Un groupe allume et éteint d'un coup des lampes, des "
                                                          "touches d'interrupteur ou des prises, en local ; Mentor "
                                                          "le comprend par son nom."), vexpand=True, visible=False)
            first = Gtk.Button(label=tr("Nouveau groupe…"), css_classes=["pill", "suggested-action"],
                               halign=Gtk.Align.CENTER)
            first.connect("clicked", lambda *_: win.new_group())
            self.no_group.set_child(first)
            self.box.append(self.no_group)

    def _flow(self) -> Gtk.FlowBox:
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, min_children_per_line=1,
                           max_children_per_line=6, column_spacing=12, row_spacing=12,
                           activate_on_single_click=True, valign=Gtk.Align.START)
        flow.connect("child-activated", lambda _f, child: self.win.open_detail(child.device) if child.device
                     else self.win.open_group(child.group))
        flow.set_filter_func(self._filter)
        return flow

    def fill(self, devices: list[catalog.Device]):
        # toutes les tuiles de TOUS les onglets à la même taille (demande de Tof) : `win.tile_sizes`, un seul
        # Gtk.SizeGroup ; sans lui, la tuile d'un capteur (grand « 23,6 °C ») voulait plus de largeur, sa section
        # comptait moins de colonnes et sortait plus large et plus haute ; d'un onglet à l'autre, pareil
        self.sizes = self.win.tile_sizes
        for t in list(self.tiles.values()) + list(self.group_tiles.values()):
            self.sizes.remove_widget(t)                  # tuiles d'avant : plus dans le gabarit commun
        for w in self.flows + self.titles:
            self.box.remove(w)
        self.flows, self.titles, self.tiles, self.group_tiles = [], [], {}, {}
        gs = self.win.group_list() if self.tab == "groups" else []
        groups: list[tuple[Optional[str], list]] = []
        if self.tab in SECTIONS:
            done = set()
            for kind, title in SECTIONS[self.tab]:
                items = [d for d in devices if (d.kind == kind if kind else d.id not in done)]
                done.update(d.id for d in items)
                if items:
                    groups.append((title(), items))
            if len(groups) == 1:
                groups = [(None, groups[0][1])]
        else:
            groups = [(None, devices)]
        if self.tab == "groups":
            groups = [(None, gs)] if gs else []
            self.no_group.set_visible(not gs)
            self.add_group.set_visible(bool(gs))           # vide : le grand bouton de la page suffit
        for title, items in groups:
            if title:
                lab = Gtk.Label(label=title, xalign=0, css_classes=["heading"], margin_top=12)
                self.box.insert_child_after(lab, self.flows[-1] if self.flows else self.box.get_first_child())
                self.titles.append(lab)
            flow = self._flow()
            anchor = self.titles[-1] if title else (self.flows[-1] if self.flows else self.box.get_first_child())
            self.box.insert_child_after(flow, anchor)
            self.flows.append(flow)
            if items is gs:
                from .groups import GroupTile
                for g in sorted(gs, key=lambda x: texts.fold(x.name)):
                    gt = GroupTile(self.win, g)
                    self.group_tiles[g.id] = gt
                    self.sizes.add_widget(gt)
                    flow.append(gt)
                continue
            for d in sorted(items, key=lambda x: texts.fold(texts.name_of(x))):
                t = Tile(self.win, d)
                self.tiles[d.id] = t
                self.sizes.add_widget(t)
                flow.append(t)
        self.update_summary()

    def _filter(self, child) -> bool:
        words = self.win.search_words()
        return not words or child.matches(words)

    def refilter(self) -> int:
        words = self.win.search_words()
        total = 0
        for i, flow in enumerate(self.flows):
            flow.invalidate_filter()
            n = sum(1 for t in list(self.tiles.values()) + list(self.group_tiles.values())
                    if t.get_parent() is flow and (not words or t.matches(words)))
            total += n
            if self.titles and i < len(self.titles):
                self.titles[i].set_visible(n > 0)
        self.empty.set_visible(bool(words) and total == 0)
        return total

    def update_summary(self):
        home = self.win.home
        if self.tab == "groups":
            gts = list(self.group_tiles.values())
            on = sum(1 for t in gts if t.mood == "on")
            self.summary.set_label(ntr("{on} allumé sur {n}", "{on} allumés sur {n}", on).format(on=on, n=len(gts))
                                   if gts else "")
            return
        devs = [t.device for t in self.tiles.values()]
        n = len(devs)
        if self.tab in POWER_TABS:
            on = sum(1 for d in devs if d.is_on(home.dps(d.id)))
            if self.tab == "lights":
                text = ntr("{on} allumée sur {n}", "{on} allumées sur {n}", on)
            else:
                text = ntr("{on} allumé sur {n}", "{on} allumés sur {n}", on)
            self.summary.set_label(text.format(on=on, n=n))
        elif self.tab == "sensors":
            opened = sum(1 for d in devs if d.kind == "contact" and d.is_open(home.dps(d.id)))
            self.summary.set_label(ntr("{n} ouverture", "{n} ouvertures", opened).format(n=opened) if opened
                                   else tr("Tout est fermé") if any(d.kind == "contact" for d in devs)
                                   else ntr("{n} capteur", "{n} capteurs", n).format(n=n))
        elif self.tab == "security":
            alarms = [d for d in devs if texts.status(d, home.dps(d.id), home.is_online(d.id))[1] == "alarm"]
            self.summary.set_label(tr("Alerte !") if alarms else tr("Rien à signaler"))
        else:
            self.summary.set_label(ntr("{n} appareil", "{n} appareils", n).format(n=n))


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Euryclée")
        self.set_default_size(settings["window_width"], settings["window_height"])
        if settings["window_maximized"]:
            self.maximize()
        self.set_size_request(360, 400)
        self.home: Optional[Home] = None
        self.pages: dict[str, TabPage] = {}
        self.scenes_page = None
        self.vacuum_page = None
        self.details: dict[str, Gtk.Window] = {}
        self.tile_sizes = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.BOTH)   # même taille pour toutes les tuiles
        self.notifier = None

        self.toast_overlay = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.switcher = Adw.ViewSwitcher(policy=Adw.ViewSwitcherPolicy.NARROW)
        header.set_title_widget(self.switcher)
        self.link_button = Gtk.MenuButton(css_classes=["flat", "eu-link"], tooltip_text=tr("Connexions"))
        link_box = Gtk.Box(spacing=6)
        self.link_icon = Gtk.Image(icon_name="network-wireless-acquiring-symbolic")
        self.link_label = Gtk.Label(css_classes=["caption"])
        link_box.append(self.link_icon)
        link_box.append(self.link_label)
        self.link_button.set_child(link_box)
        self.link_pop = Gtk.Popover()
        self.link_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6,
                                 margin_start=6, margin_end=6)
        self.link_pop.set_child(self.link_list)
        self.link_button.set_popover(self.link_pop)
        header.pack_start(self.link_button)
        menu = Gio.Menu()
        section = Gio.Menu()
        section.append(tr("Relire tous les appareils"), "win.refresh")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append(tr("Préférences"), "app.preferences")
        section.append(tr("Raccourcis clavier"), "win.show-help-overlay")
        section.append(tr("À propos d'Euryclée"), "app.about")
        menu.append_section(None, section)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True,
                                       tooltip_text=tr("Menu principal")))
        self.search_button = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text=tr("Rechercher"))
        header.pack_end(self.search_button)
        view.add_top_bar(header)
        self.search_bar = Gtk.SearchBar()
        self.search = Gtk.SearchEntry(placeholder_text=tr("Nom d'un appareil"), hexpand=True)
        clamp = Adw.Clamp(maximum_size=500)
        clamp.set_child(self.search)
        self.search_bar.set_child(clamp)
        self.search_bar.connect_entry(self.search)
        self.search_bar.set_key_capture_widget(self)
        self.search_button.bind_property("active", self.search_bar, "search-mode-enabled",
                                         GObject.BindingFlags.BIDIRECTIONAL)
        self.search.connect("search-changed", lambda *_: self._refilter())
        view.add_top_bar(self.search_bar)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.views = Adw.ViewStack()
        self.views.connect("notify::visible-child-name", self._tab_changed)
        self.switcher.set_stack(self.views)
        self.stack.add_named(self.views, "dash")
        self.stack.add_named(self._welcome(), "welcome")
        self.toast_overlay.set_child(self.stack)
        view.set_content(self.toast_overlay)
        self.bar = Adw.ViewSwitcherBar(stack=self.views)
        view.add_bottom_bar(self.bar)
        self.set_content(view)

        # onglets : icône + nom côte à côte s'il y a la place, l'un sur l'autre sinon, barre du bas en étroit
        wide = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("min-width: 1180sp"))
        wide.add_setter(self.switcher, "policy", Adw.ViewSwitcherPolicy.WIDE)
        self.add_breakpoint(wide)
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 700sp"))
        bp.add_setter(self.bar, "reveal", True)
        bp.add_setter(self.switcher, "visible", False)
        self.add_breakpoint(bp)

        for name, cb, accels in (("refresh", self.refresh_all, ["F5", "<Control>r"]),
                                 ("search", lambda: self.search_button.set_active(not self.search_button.get_active()),
                                  ["<Control>f"]),
                                 ("close", self.close, ["<Control>w"]),
                                 ("import", self.choose_file, ["<Control>o"])):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda _a, _p, cb=cb: cb())
            self.add_action(a)
            app.set_accels_for_action(f"win.{name}", accels)
        for i in range(1, 8):
            a = Gio.SimpleAction.new(f"tab{i}", None)
            a.connect("activate", lambda _a, _p, i=i: self._goto_tab(i - 1))
            self.add_action(a)
            app.set_accels_for_action(f"win.tab{i}", [f"<Alt>{i}"])
        from .shortcuts import shortcuts_window
        self.set_help_overlay(shortcuts_window())
        app.set_accels_for_action("win.show-help-overlay", ["F1", "<Control>question"])
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._help_key)
        self.add_controller(keys)
        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _t, f, *_: (self.import_file(f.get_path()), True)[1] if f.get_path() else False)
        self.stack.add_controller(drop)

        self.connect("close-request", self._closing)
        settings.connect(self._setting)
        catalog.set_unused_outlets(settings["unused_outlets"])
        catalog.set_impulse_outlets(settings["impulse_outlets"])
        GLib.timeout_add_seconds(TICK_S, self._tick)
        self.load()

    # ------------------------------------------------ accueil
    def _welcome(self) -> Gtk.Widget:
        page = Adw.StatusPage(icon_name=APP_ID, title=tr("Bienvenue dans Euryclée"),
                              description=tr("Euryclée pilote vos appareils Tuya et Smart Life directement sur le "
                                             "réseau local, sans passer par le cloud. Il lui faut le fichier "
                                             "devices.json créé par tinytuya : il contient les clés locales de "
                                             "vos appareils."))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, halign=Gtk.Align.CENTER)
        b = Gtk.Button(label=tr("Choisir le fichier devices.json…"), css_classes=["pill", "suggested-action"],
                       halign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.choose_file())
        box.append(b)
        clamp = Adw.Clamp(maximum_size=560)
        group = Adw.PreferencesGroup()
        how = Adw.ExpanderRow(title=tr("Comment obtenir ce fichier ?"),
                              subtitle=tr("Une seule fois, avec un compte gratuit de développeur Tuya"))
        for i, step in enumerate((
                tr("Installer tinytuya : pip install tinytuya (ou pipx)"),
                tr("Créer un projet sur iot.tuya.com et y lier votre compte Smart Life / Tuya"),
                tr("Lancer python3 -m tinytuya wizard et répondre à ses questions"),
                tr("Le fichier devices.json est créé dans le dossier où la commande a été lancée")), 1):
            r = Adw.ActionRow(title=f"{i}. {step}")
            r.set_title_lines(3)
            how.add_row(r)
        group.add(how)
        clamp.set_child(group)
        box.append(clamp)
        note = Gtk.Label(label=tr("Euryclée en garde une copie lisible par vous seul ; ensuite, plus rien ne "
                                  "passe par Internet."), wrap=True, justify=Gtk.Justification.CENTER,
                         css_classes=["dim-label", "caption"], max_width_chars=60)
        box.append(note)
        page.set_child(box)
        return page

    def choose_file(self):
        dialog = Gtk.FileDialog(title=tr("Fichier devices.json de tinytuya"))
        f = Gtk.FileFilter()
        f.set_name(tr("Fichiers JSON"))
        f.add_pattern("*.json")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dialog.set_filters(filters)

        def done(d, res):
            try:
                gfile = d.open_finish(res)
            except GLib.Error:
                return
            if gfile is not None and gfile.get_path():
                self.import_file(gfile.get_path())
        dialog.open(self, None, done)

    def import_file(self, path: str):
        try:
            devices = store.import_devices(path)
        except (catalog.DevicesFileError, OSError) as e:
            alert(self, tr("Ce fichier n'est pas un devices.json de tinytuya"),
                  tr("Il doit contenir la liste des appareils avec leur clé locale.") + f"\n\n{shown(str(e))}")
            return
        self.load()
        n = len([d for d in devices if not d.is_gateway])
        toast(self, ntr("{n} appareil importé", "{n} appareils importés", n).format(n=n))

    # ------------------------------------------------ mise à jour par le cloud (demande de Tof)
    def refresh_from_cloud(self, done=None):
        """Liste des appareils redemandée au cloud de Tuya avec les clés de l'API (celles des Scènes), comme le
        wizard de tinytuya : nouveaux appareils, clés changées, appareils retirés. Dans un fil ; « Annuler » remet
        l'ancien fichier. `done(message)` : fin (tests, Préférences)."""
        import json
        import threading
        from ..backend import cloud as cl
        creds = store.cloud_credentials()
        path = store.devices_path()
        try:
            with open(path, "rb") as fh:
                old_raw = fh.read()
            old = json.loads(old_raw.decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            old_raw, old = None, []
        if creds is None or not isinstance(old, list):
            return
        ids = [d.id for d in self.home.devices if d.is_gateway] + [d.id for d in self.home.devices
                                                                   if not d.is_gateway] if self.home else []
        base = os.environ.get("EURYCLEE_CLOUD")
        toast(self, tr("Mise à jour de la liste des appareils…"))

        def work():
            try:
                new, err = cl.refresh_devices(cl.TuyaCloud(creds, base=base, devices=tuple(ids)), old), None
            except cl.CloudError as e:
                new, err = None, e
            except Exception as e:                       # noqa: BLE001 — jamais un fil muet
                new, err = None, cl.CloudError("error", repr(e))
            GLib.idle_add(lambda: (self._refreshed(old, old_raw, new, err, done), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def _refreshed(self, old: list, old_raw, new, err, done):
        import json
        if err is not None:
            msg = err.msg or str(err.code)
            alert(self, tr("Mise à jour impossible"),
                  (tr("Le projet iot.tuya.com n'autorise pas cette demande (service « IoT Core »)") + "\n\n"
                   if err.denied or err.expired else "") + shown(msg))
            if done:
                done(None)
            return
        old_by = {d.get("id"): d for d in old if isinstance(d, dict)}
        new_by = {d["id"]: d for d in new}
        added = [d["name"] for i, d in new_by.items() if i not in old_by]
        removed = [str(d.get("name") or i) for i, d in old_by.items() if i not in new_by]
        rekeyed = [d["name"] for i, d in new_by.items() if i in old_by and old_by[i].get("key") != d.get("key")]
        parts = []
        if added:
            parts.append(ntr("{n} nouvel appareil : {names}", "{n} nouveaux appareils : {names}",
                             len(added)).format(n=len(added), names=", ".join(added)))
        if removed:
            parts.append(ntr("{n} retiré : {names}", "{n} retirés : {names}",
                             len(removed)).format(n=len(removed), names=", ".join(removed)))
        if rekeyed:
            parts.append(ntr("{n} clé mise à jour", "{n} clés mises à jour", len(rekeyed)).format(n=len(rekeyed)))
        if not parts and new == old:
            message = tr("Liste des appareils déjà à jour")
            toast(self, message)
            if done:
                done(message)
            return
        message = " · ".join(parts) or tr("Liste des appareils mise à jour")
        store.write_private(store.devices_path(), json.dumps(new, indent=4, ensure_ascii=False).encode("utf-8"))
        self.load()

        def undo():
            if old_raw is not None:
                store.write_private(store.devices_path(), old_raw)
                self.load()
        self.refresh_undo = undo                         # tests
        toast(self, message, tr("Annuler"), undo, timeout=8)
        if done:
            done(message)

    # ------------------------------------------------ chargement
    def load(self):
        if self.home is not None:
            self.home.stop()
            self.home = None
        try:
            devices = store.load()
        except catalog.DevicesFileError:
            devices = None
        if not devices:
            self._sync_vacuums()
            self._sync_scenes()
            self.stack.set_visible_child_name("welcome")
            self.link_button.set_visible(False)
            self.search_button.set_visible(False)
            self.switcher.set_sensitive(False)
            return
        self.home = Home(devices, post=_post, battery_low=lambda: settings["battery_low"])
        self.home.listeners.append(self._home_event)
        self.build_tabs()
        self.stack.set_visible_child_name("dash")
        self.link_button.set_visible(True)
        self.search_button.set_visible(True)
        self.switcher.set_sensitive(True)
        # EURYCLEE_PORT : tests et captures (faux appareils locaux sur un autre port)
        port = int(os.environ.get("EURYCLEE_PORT") or 6668)
        self.home.start(port=port, discover=features.enabled("discovery") and port == 6668)
        self.update_links()

    def visible_devices(self) -> list[catalog.Device]:
        hidden = set(settings["hidden"]) if not settings["show_hidden"] else set()
        return [d for d in self.home.devices if not d.is_gateway and d.id not in hidden and d.key]

    def build_tabs(self):
        current = self.views.get_visible_child_name() or settings["tab"]
        for page in list(self.pages.values()):
            for t in list(page.tiles.values()) + list(page.group_tiles.values()):
                self.tile_sizes.remove_widget(t)         # onglet reconstruit : ses tuiles quittent le gabarit
            self.views.remove(page)
        self.pages = {}
        devs = self.visible_devices()
        for tab in texts.TAB_ORDER:
            items = [d for d in devs if d.tab == tab]
            if not items and tab != "groups":
                continue
            page = TabPage(self, tab)
            page.fill(items)
            sp = self.views.add_titled_with_icon(page, tab, texts.tab_title(tab), texts.tab_icon(tab))
            self.pages[tab] = page
            sp.set_needs_attention(False)
        self._sync_vacuums()
        self._sync_scenes()
        if current in self.pages or (current == "scenes" and self.scenes_page is not None) or (
                current == "vacuum" and self.vacuum_page is not None):
            self.views.set_visible_child_name(current)
        self._sync_attention()
        self._refilter()

    def _sync_vacuums(self, reload: bool = False):
        """Onglet « Aspirateur » (Xiaomi, local) : présent si xiaomi.json en contient, après les onglets des
        appareils Tuya et avant Scènes ; les liens (fils) survivent aux reconstructions des onglets."""
        from ..backend import vacuum as vb
        want = self.home is not None and any(vb.supported(c.model) for c in vb.load_configs())
        if want and self.vacuum_page is None:
            from .vacuum import VacuumPage
            self.vacuum_page = VacuumPage(self)
        elif want:
            self.views.remove(self.vacuum_page)
            if reload:
                self.vacuum_page.reload()
        elif self.vacuum_page is not None:
            self.vacuum_page.stop()
            self.views.remove(self.vacuum_page)
            self.vacuum_page = None
        if want:
            self.views.add_titled_with_icon(self.vacuum_page, "vacuum", tr("Aspirateur"), "euryclee-vacuum-symbolic")

    def reload_vacuums(self):
        """Après un ajout / retrait dans les Préférences."""
        self._sync_vacuums(reload=True)
        self._sync_scenes()

    def _sync_scenes(self):
        """Onglet « Scènes » (cloud) : présent seulement fonctionnalité activée, toujours en dernier."""
        want = features.enabled("cloud_scenes") and self.home is not None
        if want and self.scenes_page is None:
            from .scenes import ScenesPage
            self.scenes_page = ScenesPage(self)
            self.views.add_titled_with_icon(self.scenes_page, "scenes", tr("Scènes"), "euryclee-scenes-symbolic")
        elif want:
            self.views.remove(self.scenes_page)          # reposé en dernier (après une reconstruction des onglets)
            self.views.add_titled_with_icon(self.scenes_page, "scenes", tr("Scènes"), "euryclee-scenes-symbolic")
        elif self.scenes_page is not None:
            self.views.remove(self.scenes_page)
            self.scenes_page = None

    def choose_cloud_file(self):
        dialog = Gtk.FileDialog(title=tr("Fichier tinytuya.json (clés de l'API cloud)"))
        f = Gtk.FileFilter()
        f.set_name(tr("Fichiers JSON"))
        f.add_pattern("*.json")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dialog.set_filters(filters)

        def done(d, res):
            try:
                gfile = d.open_finish(res)
            except GLib.Error:
                return
            if gfile is not None and gfile.get_path():
                self.import_cloud_file(gfile.get_path())
        dialog.open(self, None, done)

    def import_cloud_file(self, path: str) -> bool:
        try:
            store.import_cloud(path)
        except (OSError, ValueError):
            alert(self, tr("Ce fichier n'est pas un tinytuya.json"),
                  tr("Il doit contenir apiKey, apiSecret et apiRegion, comme celui écrit par "
                     "« python3 -m tinytuya wizard »."))
            return False
        toast(self, tr("Clés de l'API cloud importées"))
        if self.scenes_page is not None:
            self.scenes_page.load()
        return True

    def _tab_changed(self, *_):
        name = self.views.get_visible_child_name()
        if name and self.stack.get_visible_child_name() == "dash":
            settings["tab"] = name

    def _goto_tab(self, index: int):
        names = [t for t in texts.TAB_ORDER if t in self.pages] + (["vacuum"] if self.vacuum_page else []) + (
            ["scenes"] if self.scenes_page else [])
        if 0 <= index < len(names):
            self.views.set_visible_child_name(names[index])

    # ------------------------------------------------ événements de la maison
    def _home_event(self, kind, dev_id, *rest):
        if kind == "alert":
            self._alert(dev_id, *rest)
            return
        if kind == "link":
            self.update_links()
            for t in self._tiles():
                if t.device.parent == dev_id or t.device.id == dev_id:
                    t.update()
            return
        self.refresh_tiles(dev_id)

    def _tiles(self):
        for page in self.pages.values():
            yield from page.tiles.values()

    def refresh_tiles(self, dev_id: Optional[str] = None):
        for page in self.pages.values():
            if page.group_tiles:                     # un membre a changé : l'état des groupes aussi
                for gt in page.group_tiles.values():
                    gt.update()
            elif dev_id is None:
                for t in page.tiles.values():
                    t.update()
            elif dev_id in page.tiles:
                page.tiles[dev_id].update()
            else:
                continue
            page.update_summary()
        self._sync_attention()

    def _sync_attention(self):
        if self.home is None:
            return
        for tab, page in self.pages.items():
            alarm = any(texts.status(t.device, self.home.dps(t.device.id), self.home.is_online(t.device.id))[1]
                        == "alarm" for t in page.tiles.values())
            self.views.get_page(page).set_needs_attention(alarm)
        self.get_application().tray_changed()

    def summary_text(self) -> str:
        """Bulle et première ligne du menu de l'icône : une alerte d'abord, sinon les lumières allumées."""
        home = self.home
        devs = self.visible_devices()
        if any(texts.status(d, home.dps(d.id), home.is_online(d.id))[1] == "alarm" for d in devs):
            return tr("Alerte !")
        lights = [d for d in devs if d.tab == "lights"]
        on = sum(1 for d in lights if d.is_on(home.dps(d.id)))
        if lights:
            return (ntr("{n} lumière allumée", "{n} lumières allumées", on).format(n=on) if on
                    else tr("Toutes les lumières sont éteintes"))
        return ntr("{n} appareil", "{n} appareils", len(devs)).format(n=len(devs))

    def _tick(self):
        if self.home is not None:
            for t in self._tiles():
                if t.device.kind in ("button", "sos"):
                    t.update()
        return True

    def update_links(self):
        home = self.home
        if home is None:
            return
        clear_box(self.link_list)
        roots = [d for d in home.roots() if d.id in (home.hub.links if home.hub else {})]
        statuses = [home.links.get(r.id, ("connecting", ""))[0] for r in roots]
        n_ok = statuses.count("online")
        if not roots:
            icon, label = "network-wireless-offline-symbolic", tr("Aucune connexion")
        elif n_ok == len(roots):
            icon, label = "network-wireless-signal-excellent-symbolic", tr("Connecté")
        elif any(s == "connecting" for s in statuses):
            icon, label = "network-wireless-acquiring-symbolic", tr("Connexion…")
        elif n_ok:
            icon, label = "network-wireless-signal-ok-symbolic", tr("{ok} connexions sur {n}").format(ok=n_ok,
                                                                                                    n=len(roots))
        else:
            icon, label = "network-wireless-offline-symbolic", tr("Hors ligne")
        self.link_icon.set_from_icon_name(icon)
        self.link_label.set_label(label)
        title = Gtk.Label(label=tr("Connexions locales"), xalign=0, css_classes=["heading"], margin_bottom=4)
        self.link_list.append(title)
        for r in roots:
            status, detail = home.links.get(r.id, ("connecting", ""))
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            name = Gtk.Label(label=shown(texts.name_of(r)), xalign=0)
            kids = sum(1 for d in home.devices if d.parent == r.id)
            parts = [texts.link_text(status)]
            if r.ip:
                parts.append(r.ip)
            if kids:
                parts.append(ntr("{n} appareil", "{n} appareils", kids).format(n=kids))
            info = Gtk.Label(label=" · ".join(parts), xalign=0, css_classes=["dim-label", "caption"])
            row.append(name)
            row.append(info)
            if status == "noaddress":
                row.append(Gtk.Label(label=tr("Allumé ? Euryclée l'attend sur le réseau ; adresse réglable dans les "
                                              "Préférences"), xalign=0, wrap=True, max_width_chars=40,
                                     css_classes=["dim-label", "caption"]))
            elif status == "badkey":
                row.append(Gtk.Label(label=tr("Clé locale changée (appareil réappairé ?) : refaire le devices.json"),
                                     xalign=0, wrap=True, max_width_chars=40, css_classes=["warning", "caption"]))
            line = Gtk.Box(spacing=10)
            icon = texts.GATEWAY_ICON if kids or r.is_gateway else texts.KIND_ICONS.get(r.kind, "euryclee-device")
            art = Gtk.Image(icon_name=icon, pixel_size=36, css_classes=["eu-art"], valign=Gtk.Align.START)
            if status != "online":
                art.add_css_class("offline")
            line.append(art)
            line.append(row)
            self.link_list.append(line)

    # ------------------------------------------------ commandes
    def tab_power(self, tab: str, on: bool):
        page = self.pages.get(tab)
        if self.home is None or page is None:
            return
        words = self.search_words()
        ids = [t.device.id for t in page.tiles.values() if not words or t.matches(words)]
        n = self.home.set_tab_power(tab, on, ids)
        if not n:
            toast(self, tr("Aucun appareil joignable"))

    def refresh_all(self):
        if self.scenes_page is not None and self.views.get_visible_child_name() == "scenes":
            self.scenes_page.load()                       # F5 / Ctrl+R sur l'onglet Scènes : relire le cloud
            return
        if self.home is not None:
            self.home.refresh()
            toast(self, tr("Appareils relus"))

    def offline_toast(self, d: catalog.Device):
        toast(self, tr("« {name} » n'est pas joignable").format(name=shown(texts.name_of(d))))

    def open_detail(self, d: catalog.Device):
        win = self.details.get(d.id)
        if win is not None:
            win.present()
            return
        from .detail import DetailWindow
        win = DetailWindow(self, d)
        self.details[d.id] = win
        win.connect("close-request", lambda *_: (self.details.pop(d.id, None), False)[1])
        win.present(self)

    # ------------------------------------------------ groupes de lumières (backend/groups.py, ui/groups.py)
    def group_list(self) -> list:
        from .groups import all_groups
        return [g for g in all_groups() if self.home is not None and self.home.group_members(g)]

    def open_group(self, g):
        from .groups import GroupWindow
        w = self.details.get(g.key)
        if w is not None:
            w.present()
            return
        w = GroupWindow(self, g)
        self.details[g.key] = w
        w.connect("close-request", lambda *_: (self.details.pop(g.key, None), False)[1])
        w.present(self)

    def new_group(self):
        self.edit_group(None)

    def edit_group(self, g, parent=None):
        from .groups import GroupEditor, all_groups, save_groups

        def done(new):
            gs = all_groups()
            for i, old in enumerate(gs):
                if old.id == new.id:
                    gs[i] = new
                    break
            else:
                gs.append(new)
            w = self.details.pop(new.key, None)
            if w is not None:
                w.close()
            save_groups(gs)
            toast(self, (tr("Groupe « {0} » modifié") if g else tr("Groupe « {0} » créé")).format(new.name))
        GroupEditor(self, g, done).present(parent or self)

    def delete_group(self, g):
        from .groups import all_groups, save_groups
        before = all_groups()
        save_groups([x for x in before if x.id != g.id])
        toast(self, tr("Groupe « {0} » supprimé").format(g.name), tr("Annuler"), lambda: save_groups(before))

    def rename(self, d: catalog.Device, name: str):
        names = dict(settings["names"]) if isinstance(settings["names"], dict) else {}
        name = name.strip()
        if name and name != d.name:
            names[d.id] = name
        else:
            names.pop(d.id, None)
        settings["names"] = names
        self.refresh_tiles(d.id)
        w = self.details.get(d.id)
        if w is not None:
            w.set_title(shown(texts.name_of(d)))

    def set_hidden(self, d: catalog.Device, hidden: bool):
        lst = [x for x in settings["hidden"] if isinstance(x, str) and x != d.id]
        if hidden:
            lst.append(d.id)
        settings["hidden"] = lst

    # ------------------------------------------------ recherche
    def search_words(self) -> list[str]:
        if not self.search_bar.get_search_mode():
            return []
        return texts.fold(self.search.get_text()).split()

    def _refilter(self):
        for page in self.pages.values():
            page.refilter()

    # ------------------------------------------------ alertes
    def _alert(self, dev_id: str, nature: str, value):
        d = self.home.by_id.get(dev_id) if self.home else None
        if d is None or (d.id in settings["hidden"] and not settings["show_hidden"]):
            return
        name = shown(texts.name_of(d))
        if nature in ("smoke", "sos", "siren"):
            if not features.enabled("alerts"):
                return
            title = {"smoke": tr("Fumée détectée"), "sos": tr("SOS"), "siren": tr("La sirène sonne")}[nature]
            self._notify(f"alert-{dev_id}", title, name, texts.KIND_ICONS.get(d.kind, "dialog-warning-symbolic"),
                         urgent=True)
            toast(self, f"{title} — {name}")
        elif nature == "open":
            if features.enabled("door_alerts"):
                self._notify(f"open-{dev_id}", tr("Ouverture"), tr("{name} vient d'être ouverte").format(name=name),
                             "euryclee-sensor-symbolic")
        elif nature == "battery":
            if features.enabled("battery_alerts"):
                self._notify(f"battery-{dev_id}", tr("Batterie faible"),
                             tr("{name} : {pct} %").format(name=name, pct=value), "battery-caution-symbolic")

    def _notify(self, nid: str, title: str, body: str, icon: str, urgent: bool = False):
        if self.notifier is None:
            from .notify import Notifier
            self.notifier = Notifier(self.get_application())
        self.notifier.send(nid, title, body, icon, urgent=urgent)

    # ------------------------------------------------ divers
    def _setting(self, key, value):
        if self.home is None:
            return
        if key == "unused_outlets":
            catalog.set_unused_outlets(value)
            self.build_tabs()
        elif key == "impulse_outlets":
            catalog.set_impulse_outlets(value)
            self.build_tabs()
        elif key in ("hidden", "show_hidden", "names", "groups"):
            self.build_tabs()
        elif key == "outlet_names":
            self.refresh_tiles()
        elif key == "features":
            self.home_discovery()
            self._sync_scenes()
        elif key == "trial_end" and self.scenes_page is not None:
            self.scenes_page._sync_trial()

    def home_discovery(self):
        hub = self.home.hub if self.home else None
        if hub is None:
            return
        want = features.enabled("discovery")
        running = hub.discovery is not None and hub.discovery.is_alive()
        if want and not running:
            from ..backend.hub import Discovery
            hub.discovery = Discovery({d.id for d in self.home.roots()}, hub._emit)
            hub.discovery.start()
        elif not want and running:
            hub.discovery.stop()
            hub.discovery = None

    def set_address(self, dev_id: str, ip: str):
        """Adresse tapée dans les Préférences (réseau qui bloque les annonces)."""
        if self.home is None or self.home.hub is None:
            return
        d = self.home.by_id.get(dev_id)
        if d is None:
            return
        store.remember_addresses({dev_id: (ip, d.version or "3.3")})
        link = self.home.hub.links.get(dev_id)
        if link is not None:
            link.set_address(ip, d.version or "3.3")

    def _help_key(self, _ctrl, keyval, keycode, state):
        """Filet de Nausicaa : « ? » d'un clavier QWERTZ / AZERTY (Maj+ß, Maj+,) n'atteint pas toujours Ctrl+?."""
        if not state & Gdk.ModifierType.CONTROL_MASK:
            return False
        display = self.get_display()
        ok, kv, *_ = display.translate_key(keycode, state & ~Gdk.ModifierType.CONTROL_MASK, 0)
        if ok and Gdk.keyval_to_unicode(kv) == ord("?"):
            self.activate_action("win.show-help-overlay", None)
            return True
        return False

    def _closing(self, *_):
        w, h = self.get_default_size()
        maximized = self.is_maximized()
        if not maximized:
            settings["window_width"], settings["window_height"] = w, h
        settings["window_maximized"] = maximized
        if self.get_application().window_closing():
            return True                          # cachée : Euryclée continue en arrière-plan
        settings.disconnect(self._setting)
        for win in list(self.details.values()):
            win.close()
        if self.vacuum_page is not None:
            self.vacuum_page.stop()
        if self.home is not None:
            self.home.stop()
            self.home = None
        return False
