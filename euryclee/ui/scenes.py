"""Onglet « Scènes » (fonctionnalité `cloud_scenes`, coupée par défaut) : scènes Smart Life à lancer, automatisations
à activer ou couper, par l'API cloud de Tuya (backend/cloud.py). Toutes les requêtes dans un fil ; la plus récente
lecture gagne. Fin de l'essai gratuit de l'API : date notée dans les Préférences (Tuya ne la donne pas par l'API),
rappelée en tête de l'onglet ; essai expiré : page claire avec le lien de renouvellement."""

from __future__ import annotations

import datetime
import os
import threading
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..backend import cloud as cl  # noqa: E402
from ..backend import store  # noqa: E402
from ..i18n import ntr, tr  # noqa: E402
from ..settings import settings  # noqa: E402
from .common import shown, toast  # noqa: E402

IOT_URL = "https://iot.tuya.com/cloud/"


def run_bg(fn: Callable, done: Callable[[object, Optional[Exception]], None]):
    def work():
        try:
            res, err = fn(), None
        except Exception as e:        # noqa: BLE001 — rendu à l'interface
            res, err = None, e
        GLib.idle_add(lambda: (done(res, err), False)[1])
    threading.Thread(target=work, daemon=True).start()


def parse_date(text: str) -> Optional[datetime.date]:
    """« 2027-02-25 », « 25/02/2027 », « 25.02.2027 », « 25-02-2027 » (vu chez Tof : la date tapée à la française
    était refusée en silence et rien n'était gardé)."""
    text = text.strip()
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        pass
    for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return datetime.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def trial_text() -> tuple[str, str]:
    """(texte, humeur) de la fin d'essai notée dans les Préférences ; humeur = ok, soon, over, ''."""
    end = parse_date(settings["trial_end"]) if isinstance(settings["trial_end"], str) else None
    if end is None:
        return "", ""
    days = (end - datetime.date.today()).days
    when = end.strftime("%d/%m/%Y")
    if days < 0:
        return tr("Essai de l'API cloud terminé le {date}").format(date=when), "over"
    text = ntr("Essai de l'API cloud jusqu'au {date} (encore {n} jour)",
               "Essai de l'API cloud jusqu'au {date} (encore {n} jours)", days).format(date=when, n=days)
    return text, "soon" if days <= 14 else "ok"


def open_iot(widget):
    Gtk.UriLauncher.new(IOT_URL).launch(widget.get_root(), None, None, None)


class ScenesPage(Gtk.ScrolledWindow):
    def __init__(self, win):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        self.api: Optional[cl.TuyaCloud] = None
        self.seq = 0
        self.scenes: list[cl.Scene] = []
        self.autos: list[cl.Scene] = []
        clamp = Adw.Clamp(maximum_size=760)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=24,
                           margin_start=18, margin_end=18)
        clamp.set_child(self.box)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(clamp, "list")
        self.status = Adw.StatusPage(icon_name="euryclee-scenes-symbolic", vexpand=True)
        self.status_button = Gtk.Button(css_classes=["pill", "suggested-action"], halign=Gtk.Align.CENTER)
        self.status_button.connect("clicked", lambda *_: self._status_action())
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, halign=Gtk.Align.CENTER)
        buttons.append(self.status_button)
        # « Réessayer » toujours là (vu chez Tof : après avoir souscrit un service, rien pour relire sans relancer)
        self.retry_button = Gtk.Button(label=tr("Réessayer"), css_classes=["pill"], halign=Gtk.Align.CENTER)
        self.retry_button.connect("clicked", lambda *_: self.load())
        buttons.append(self.retry_button)
        self.status.set_child(buttons)
        self._action = None
        self.stack.add_named(self.status, "status")
        self.loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, valign=Gtk.Align.CENTER)
        spin = Gtk.Spinner(spinning=True, width_request=32, height_request=32, halign=Gtk.Align.CENTER)
        self.loading.append(spin)
        self.loading.append(Gtk.Label(label=tr("Lecture des scènes sur le cloud de Tuya…"), css_classes=["dim-label"]))
        self.stack.add_named(self.loading, "loading")
        self.set_child(self.stack)

        head = Gtk.Box(spacing=8)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.summary = Gtk.Label(xalign=0, css_classes=["title-4"])
        titles.append(self.summary)
        self.trial = Gtk.Label(xalign=0, css_classes=["caption", "dim-label"], wrap=True)
        titles.append(self.trial)
        head.append(titles)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                             tooltip_text=tr("Relire les scènes"))
        refresh.connect("clicked", lambda *_: self.load())
        head.append(refresh)
        self.box.append(head)
        self.scene_group = Adw.PreferencesGroup(title=tr("Scènes"),
                                                description=tr("Les scènes « Appuyer pour exécuter » de Smart Life"))
        self.box.append(self.scene_group)
        self.auto_group = Adw.PreferencesGroup(title=tr("Automatisations"),
                                               description=tr("Activées, elles se déclenchent toutes seules, même PC "
                                                              "éteint"))
        self.box.append(self.auto_group)
        self._rows: list = []
        # fenêtres de détails ouvertes (section « Scènes et automatisations ») : prévenues à chaque lecture
        self.listeners: list[Callable[[], None]] = []
        self.load()

    # ------------------------------------------------ lecture
    def _client(self) -> Optional[cl.TuyaCloud]:
        creds = store.cloud_credentials()
        if creds is None:
            return None
        base = os.environ.get("EURYCLEE_CLOUD")          # tests et captures : faux serveur local
        if self.api is None or self.api.creds != creds:
            home = self.win.home
            devices = [d.id for d in home.devices if d.is_gateway] + [d.id for d in home.devices if not d.is_gateway] \
                if home is not None else []
            self.api = cl.TuyaCloud(creds, base=base, devices=tuple(devices))
        return self.api

    def load(self):
        api = self._client()
        self._sync_trial()
        if api is None:
            self._show_status(tr("Clés de l'API cloud manquantes"),
                              tr("Importez le tinytuya.json écrit par « python3 -m tinytuya wizard » (à côté du "
                                 "devices.json) : il contient les clés de votre projet iot.tuya.com."),
                              tr("Importer le tinytuya.json…"), self.win.choose_cloud_file)
            return
        self.seq += 1
        seq = self.seq
        if not self.scenes and not self.autos:
            self.stack.set_visible_child_name("loading")
        run_bg(lambda: (api.scenes(), api.automations()), lambda res, err: self._loaded(seq, res, err))

    def _loaded(self, seq, res, err):
        if seq != self.seq:
            return
        if err is not None:
            self._error(err)
            return
        self.scenes, self.autos = res
        self._fill()

    def _error(self, err):
        detail = ""
        if isinstance(err, cl.CloudError) and err.code not in ("network",):
            detail = "\n\n" + tr("Réponse de Tuya : {msg} (code {code})").format(msg=shown(err.msg), code=err.code)
            if err.path:
                detail += "\n" + err.path
        if isinstance(err, cl.CloudError) and err.expired:
            self._show_status(tr("L'essai de l'API cloud a expiré"),
                              tr("Tuya demande de prolonger l'essai gratuit « IoT Core » de votre projet, sur "
                                 "iot.tuya.com. Le reste d'Euryclée marche sans : tout y est en local.") + detail,
                              tr("Ouvrir iot.tuya.com"), lambda: open_iot(self))
        elif isinstance(err, cl.CloudError) and err.denied:
            self._show_status(tr("Les scènes ne sont pas autorisées pour votre projet"),
                              tr("Sur iot.tuya.com, menu Cloud → Cloud Services : abonnez votre projet au service des "
                                 "scènes (« Smart Home Scene Linkage » ou « Scene Automation »), puis autorisez-le "
                                 "dans l'onglet « Service API » du projet.") + detail,
                              tr("Ouvrir iot.tuya.com"), lambda: open_iot(self))
        elif isinstance(err, cl.CloudError) and err.code == "network":
            self._show_status(tr("Cloud de Tuya injoignable"),
                              tr("Pas de connexion à Internet, ou serveurs de Tuya indisponibles."),
                              tr("Réessayer"), self.load)
        else:
            code = err.code if isinstance(err, cl.CloudError) else ""
            msg = err.msg if isinstance(err, cl.CloudError) else str(err)
            self._show_status(tr("Le cloud de Tuya refuse la demande"),
                              f"{shown(msg)} ({code})" if code else shown(msg), tr("Réessayer"), self.load)

    def _show_status(self, title, text, button, action):
        self.status.set_title(title)
        self.status.set_description(GLib.markup_escape_text(text))
        self.status_button.set_label(button)
        self._action = action
        self.retry_button.set_visible(action != self.load)
        self.stack.set_visible_child_name("status")

    def _status_action(self):
        if self._action is not None:
            self._action()

    def _sync_trial(self):
        text, mood = trial_text()
        self.trial.set_label(text or tr("Par le cloud de Tuya · date de fin de l'essai : Préférences → Appareils"))
        for c in ("warning", "error"):
            self.trial.remove_css_class(c)
        if mood == "soon":
            self.trial.add_css_class("warning")
        elif mood == "over":
            self.trial.add_css_class("error")

    def _fill(self):
        for group, row in self._rows:
            group.remove(row)
        self._rows = []
        for s in self.scenes:
            row = Adw.ActionRow(title=shown(s.name))
            row.set_use_markup(False)
            row.set_title(shown(s.name))
            b = Gtk.Button(label=tr("Lancer"), valign=Gtk.Align.CENTER, css_classes=["pill", "eu-small-pill"])
            b.connect("clicked", lambda b, s=s: self._run(s, b))
            row.add_suffix(b)
            row.set_activatable_widget(b)
            self.scene_group.add(row)
            self._rows.append((self.scene_group, row))
        for a in self.autos:
            row = Adw.SwitchRow(active=a.enabled)
            row.set_use_markup(False)
            row.set_title(shown(a.name))
            row.connect("notify::active", lambda r, *_, a=a: self._toggle(a, r))
            self.auto_group.add(row)
            self._rows.append((self.auto_group, row))
        for cb in list(self.listeners):
            cb()
        self.scene_group.set_visible(bool(self.scenes))
        self.auto_group.set_visible(bool(self.autos))
        n, m = len(self.scenes), len(self.autos)
        self.summary.set_label(ntr("{n} scène", "{n} scènes", n).format(n=n) + " · "
                               + ntr("{n} automatisation", "{n} automatisations", m).format(n=m))
        if not n and not m:
            trace = "\n".join(self.api.trace) if self.api is not None else ""
            self._show_status(tr("Aucune scène"), tr("Créez vos scènes et automatisations dans l'appli Smart Life ; "
                                                     "elles apparaîtront ici.")
                              + ("\n\n" + tr("Ce que Tuya a répondu :") + "\n" + trace if trace else ""),
                              tr("Relire"), self.load)
            return
        self.stack.set_visible_child_name("list")

    # ------------------------------------------------ commandes
    def linked(self, device_id: str) -> list:
        """Scènes puis automatisations qui citent cet appareil (conditions ou actions) ; [] avant la lecture."""
        return cl.linked(device_id, list(self.scenes) + list(self.autos))

    def run(self, s: cl.Scene, button: Gtk.Button):
        self._run(s, button)

    def toggle(self, a: cl.Scene, row: Adw.SwitchRow):
        self._toggle(a, row)

    def _run(self, s: cl.Scene, button: Gtk.Button):
        api = self._client()
        if api is None:
            return
        button.set_sensitive(False)

        def done(_res, err):
            button.set_sensitive(True)
            if err is not None:
                toast(button, tr("« {name} » : échec ({error})").format(name=shown(s.name), error=_short(err)))
            else:
                toast(button, tr("« {name} » lancée").format(name=shown(s.name)))
        run_bg(lambda: api.run_scene(s.id, s.home), done)

    def _toggle(self, a: cl.Scene, row: Adw.SwitchRow):
        want = row.get_active()
        if want == a.enabled:
            return
        api = self._client()
        if api is None:
            return
        row.set_sensitive(False)

        def done(_res, err):
            row.set_sensitive(True)
            if err is not None:
                row.set_active(a.enabled)        # remis comme avant (le _toggle qui suit ne renvoie rien)
                toast(row, tr("« {name} » : échec ({error})").format(name=shown(a.name), error=_short(err)))
            else:
                a.enabled = want
                toast(row, (tr("« {name} » activée") if want else tr("« {name} » coupée")).format(name=shown(a.name)))
                self._fill()                     # l'onglet et les fenêtres de détails suivent
        run_bg(lambda: api.set_automation(a.id, want, a.home), done)


def _short(err) -> str:
    if isinstance(err, cl.CloudError):
        if err.expired:
            return tr("essai expiré")
        if err.denied:
            return tr("non autorisé") + f" ({err.code})"
        if err.code == "network":
            return tr("pas de réseau")
        return str(err.code)
    return str(err)

