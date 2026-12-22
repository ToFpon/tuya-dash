"""Groupes de lumières (backend/groups.py) dans l'interface : onglet « Groupes » (toujours là : on y crée le premier), fenêtre d'un groupe (interrupteur, luminosité, membres un par un) et fenêtre « Nouveau groupe » /
« Modifier le groupe » (nom + appareils à cocher : lumières, interrupteurs touche par touche, prises).

Tout est local : chaque membre est commandé par sa propre connexion, comme depuis sa tuile."""

from __future__ import annotations

from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ..backend import groups  # noqa: E402
from ..i18n import ntr, tr  # noqa: E402
from ..settings import settings  # noqa: E402
from . import texts  # noqa: E402
from .common import DialogWindow, plain, shown, toast  # noqa: E402
from .tiles import MOODS, TILE_ICON  # noqa: E402

GROUP_ICON = "euryclee-group"            # mélange (interrupteur, prise, ampoule) ; tools/group_icons.py
KIND_GROUP_ICONS = {"light": "euryclee-group-lights", "switch": "euryclee-group-switches",
                    "plug": "euryclee-group-plugs"}
CANDIDATE_TABS = ("lights", "switches", "plugs")


def all_groups() -> list[groups.Group]:
    return groups.load(settings["groups"])


def save_groups(gs: list[groups.Group]):
    settings["groups"] = groups.dump(gs)


def member_label(d, dp: Optional[str]) -> str:
    if dp is None:
        return texts.name_of(d)
    idx = next((i for i, x in enumerate(d.power_dps()) if x.id == dp), 0)
    return f"{texts.name_of(d)} · {texts.outlet_name(d, idx)}"


def group_icon(home, g) -> str:
    """Trois ampoules, trois interrupteurs ou trois prises si tous les membres sont de la même sorte (demande de
    Tof : un groupe d'interrupteurs ne doit pas montrer des ampoules), sinon l'icône du mélange."""
    kinds = {d.kind for d, _dp in home.group_members(g)}
    return KIND_GROUP_ICONS.get(kinds.pop(), GROUP_ICON) if len(kinds) == 1 else GROUP_ICON


def state_text(home, g) -> tuple[str, str]:
    on, total, level = home.group_state(g)
    if not total:
        return tr("Aucun appareil"), "unknown"
    lights = all(d.kind == "light" for d, _dp in home.group_members(g))   # sinon « appareils » (interrupteurs…)
    if not on:
        return ((ntr("{n} lumière, éteinte", "{n} lumières, toutes éteintes", total) if lights
                 else ntr("{n} appareil, éteint", "{n} appareils, tous éteints", total)).format(n=total), "off")
    text = (tr("Tout allumé") if on == total
            else (ntr("{on} allumée sur {n}", "{on} allumées sur {n}", on) if lights
                  else ntr("{on} allumé sur {n}", "{on} allumés sur {n}", on)).format(on=on, n=total))
    if level is not None:
        text += f" · {round(level * 100)} %"
    return text, "on"


class GroupTile(Gtk.FlowBoxChild):
    """Comme une tuile d'appareil : icône, nom, état, interrupteur. Clic = fenêtre du groupe."""

    def __init__(self, win, group: groups.Group):
        super().__init__()
        self.win = win
        self.group = group
        self.device = None
        self.add_css_class("eu-tile-slot")
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["card", "eu-tile", "eu-group"])
        self.card = card
        top = Gtk.Box(spacing=8)
        self.icon = Gtk.Image(icon_name=group_icon(win.home, group), pixel_size=TILE_ICON, css_classes=["eu-art"],
                              valign=Gtk.Align.CENTER, halign=Gtk.Align.START)
        top.append(self.icon)
        top.append(Gtk.Box(hexpand=True))
        self.switch = Gtk.Switch(valign=Gtk.Align.START, tooltip_text=tr("Allumer ou éteindre tout le groupe"))
        self.switch.connect("notify::active", self._switched)
        top.append(self.switch)
        card.append(top)
        name_row = Gtk.Box(spacing=6, margin_top=6)
        self.name = Gtk.Label(xalign=0, ellipsize=3, css_classes=["heading"], hexpand=True)
        name_row.append(self.name)
        card.append(name_row)
        self.state = Gtk.Label(xalign=0, ellipsize=3, css_classes=["dim-label", "caption"])
        card.append(self.state)
        self.set_child(card)
        self._quiet = False
        self.mood = ""
        self.update()

    def update(self):
        home = self.win.home
        text, mood = state_text(home, self.group)
        self.name.set_label(shown(self.group.name))
        self.state.set_label(text)
        self.set_tooltip_text(f"{shown(self.group.name)}\n{text}")
        if mood != self.mood:
            for m in MOODS:
                self.card.remove_css_class(m)
            self.card.add_css_class(mood)
            self.mood = mood
        self._quiet = True
        self.switch.set_active(mood == "on")
        self.switch.set_sensitive(mood != "unknown")
        self._quiet = False

    def matches(self, words: list[str]) -> bool:
        hay = texts.fold(self.group.name + " " + " ".join(member_label(d, dp)
                                                           for d, dp in self.win.home.group_members(self.group)))
        return all(w in hay for w in words)

    def _switched(self, sw, *_):
        if self._quiet:
            return
        n, total = self.win.home.set_group_power(self.group, sw.get_active())
        if n < total:
            toast(self.win, ntr("{n} appareil ne répond pas", "{n} appareils ne répondent pas", total - n)
                  .format(n=total - n))
        self.update()


class GroupWindow(DialogWindow):
    """Fenêtre d'un groupe : tout allumer / éteindre, luminosité, chaque membre, Modifier, Supprimer."""

    def __init__(self, win, group: groups.Group):
        super().__init__(title=shown(group.name), content_width=460, content_height=600)
        from .detail import SliderRow
        self.win = win
        self.home = win.home
        self.group = group
        view = Adw.ToolbarView()
        head = Adw.HeaderBar()
        edit = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text=tr("Modifier le groupe"))
        edit.connect("clicked", lambda *_: win.edit_group(self.group, self))
        head.pack_start(edit)
        view.add_top_bar(head)
        self.toasts = Adw.ToastOverlay()
        self.toast_overlay = self.toasts
        page = Adw.PreferencesPage()
        self.toasts.set_child(page)
        view.set_content(self.toasts)
        self.set_child(view)

        top = Adw.PreferencesGroup()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_bottom=6)
        box.append(Gtk.Image(icon_name=group_icon(self.home, group), pixel_size=120, css_classes=["eu-art"],
                             halign=Gtk.Align.CENTER))
        self.state_label = Gtk.Label(css_classes=["title-3"], wrap=True, justify=Gtk.Justification.CENTER)
        box.append(self.state_label)
        top.add(box)
        page.add(top)

        ctl = Adw.PreferencesGroup()
        self.power = Adw.SwitchRow(title=tr("Allumer tout le groupe"))
        self.power.connect("notify::active", self._power)
        ctl.add(self.power)
        self.bright = None
        if self.home.group_dimmable(group):
            self.bright = SliderRow(tr("Luminosité"), self._bright, "display-brightness-symbolic")
            ctl.add(self.bright)
        page.add(ctl)

        self.members = Adw.PreferencesGroup(title=tr("Dans ce groupe"))
        self.rows: list[tuple] = []
        for d, dp in self.home.group_members(group):
            row = plain(Adw.SwitchRow(), shown(member_label(d, dp)))
            row.connect("notify::active", self._member, d, dp)
            self.members.add(row)
            self.rows.append((row, d, dp))
        page.add(self.members)

        bottom = Adw.PreferencesGroup()
        delete = Gtk.Button(label=tr("Supprimer le groupe"), css_classes=["destructive-action", "pill"],
                            halign=Gtk.Align.CENTER)
        delete.connect("clicked", lambda *_: (self.close(), win.delete_group(self.group)))
        bottom.add(delete)
        page.add(bottom)
        self._quiet = False
        self.home.listeners.append(self._changed)
        self.connect("close-request", self._closing)
        self.refresh()

    def _closing(self, *_):
        if self._changed in self.home.listeners:
            self.home.listeners.remove(self._changed)
        return False

    def _changed(self, kind, dev_id, *rest):
        if kind in ("state", "online", "link"):
            self.refresh()

    def refresh(self):
        text, mood = state_text(self.home, self.group)
        on, total, level = self.home.group_state(self.group)
        self.state_label.set_label(text)
        self._quiet = True
        self.power.set_active(on > 0)
        if self.bright is not None:
            self.bright.set_fraction(level)
        for row, d, dp in self.rows:
            row.set_active(bool(self.home.member_on(d, dp)))
            row.set_sensitive(self.home.is_online(d.id) is not False)
        self._quiet = False

    def _power(self, row, *_):
        if not self._quiet:
            self.home.set_group_power(self.group, row.get_active())

    def _bright(self, f: float):
        self.home.set_group_brightness(self.group, f)

    def _member(self, row, _pspec, d, dp):
        if not self._quiet and not self.home.set_power(d.id, row.get_active(), dp):
            toast(self.toasts, tr("« {name} » n'est pas joignable").format(name=shown(texts.name_of(d))))
            self.refresh()


class GroupEditor(DialogWindow):
    """Nouveau groupe / modifier : nom + appareils à cocher. `done(group)` à l'enregistrement."""

    def __init__(self, win, group: Optional[groups.Group], done):
        super().__init__(title=tr("Modifier le groupe") if group else tr("Nouveau groupe"),
                         content_width=460, content_height=640)
        self.win = win
        self.group = group
        self.done = done
        view = Adw.ToolbarView()
        head = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=tr("Annuler"))
        cancel.connect("clicked", lambda *_: self.close())
        head.pack_start(cancel)
        self.save = Gtk.Button(label=tr("Enregistrer"), css_classes=["suggested-action"])
        self.save.connect("clicked", self._save)
        head.pack_end(self.save)
        view.add_top_bar(head)
        page = Adw.PreferencesPage()
        view.set_content(page)
        self.set_child(view)

        g = Adw.PreferencesGroup(description=tr("Un groupe s'allume et s'éteint d'un coup, en local ; Mentor le "
                                                "comprend par son nom (« Mentor, allume le séjour »)."))
        self.name = Adw.EntryRow(title=tr("Nom"))
        self.name.set_text(group.name if group else "")
        self.name.connect("changed", lambda *_: self._sync())
        g.add(self.name)
        page.add(g)

        chosen = set(group.members) if group else set()
        self.checks: list[tuple[Gtk.CheckButton, str]] = []
        home = win.home
        devs = [d for d in win.visible_devices() if d.tab in CANDIDATE_TABS and d.power_dps()]
        for tab in CANDIDATE_TABS:
            items = sorted((d for d in devs if d.tab == tab), key=lambda x: texts.fold(texts.name_of(x)))
            if not items:
                continue
            grp = Adw.PreferencesGroup(title=texts.tab_title(tab))
            for d in items:
                outs = d.power_dps()
                keys = [(d.id, None)] if len(outs) == 1 else [(f"{d.id}:{x.id}", x.id) for x in outs]
                for key, dp in keys:
                    row = plain(Adw.ActionRow(activatable=True), shown(member_label(d, dp)))
                    check = Gtk.CheckButton(active=key in chosen, valign=Gtk.Align.CENTER)
                    check.connect("toggled", lambda *_: self._sync())
                    row.add_prefix(check)
                    row.set_activatable_widget(check)
                    if home.is_online(d.id) is False:
                        row.set_subtitle(tr("Hors ligne"))
                    grp.add(row)
                    self.checks.append((check, key))
            page.add(grp)
        self._sync()

    def members(self) -> list[str]:
        """Membres cochés, plus ceux dont la tuile est masquée : pas dans la liste, ils quittaient le groupe."""
        listed = {groups.split_member(key)[0] for _c, key in self.checks}
        old = self.group.members if self.group else []
        return ([m for m in old if groups.split_member(m)[0] not in listed]
                + [key for c, key in self.checks if c.get_active()])

    def _sync(self):
        self.save.set_sensitive(bool(self.name.get_text().strip()) and bool(self.members()))

    def _save(self, *_):
        name = self.name.get_text().strip()
        if not name or not self.members():
            return
        g = groups.Group(self.group.id if self.group else groups.new_id(), name, self.members())
        self.close()
        self.done(g)
