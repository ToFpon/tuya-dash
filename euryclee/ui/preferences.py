"""Préférences (Adw.PreferencesWindow : vraie fenêtre, le thème du système s'y applique). Reprises d'Éos."""

from __future__ import annotations

import ipaddress

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .. import autostart, features  # noqa: E402
from ..backend import store  # noqa: E402
from ..i18n import LANGUAGE_NAMES, ntr, tr  # noqa: E402
from ..settings import settings  # noqa: E402
from . import texts  # noqa: E402
from .common import alert, combo_row, shown  # noqa: E402


def apply_theme():
    Adw.StyleManager.get_default().set_color_scheme({
        "light": Adw.ColorScheme.FORCE_LIGHT,
        "dark": Adw.ColorScheme.FORCE_DARK,
    }.get(settings["theme"], Adw.ColorScheme.DEFAULT))


def _choice(title: str, key: str, labels: list[str], values: list, subtitle: str = "") -> Adw.ComboRow:
    cur = settings[key]
    row = combo_row(title, labels, values.index(cur) if cur in values else 0, subtitle)
    row.connect("notify::selected", lambda r, *_: settings.__setitem__(key, values[r.get_selected()]))
    return row


class PreferencesWindow(Adw.PreferencesWindow):
    def __init__(self, parent=None):
        super().__init__(title=tr("Préférences"), search_enabled=False, default_width=620, default_height=600,
                         transient_for=parent)
        self.main = parent
        self.add(self._general())
        self.add(self._devices())
        self.add(self._features())

    def _general(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title=tr("Général"), icon_name="preferences-system-symbolic", name="general")
        look = Adw.PreferencesGroup(title=tr("Apparence"))
        theme = _choice(tr("Style"), "theme", [tr("Comme le système"), tr("Clair"), tr("Sombre")],
                        ["system", "light", "dark"])
        theme.connect("notify::selected", lambda *_: apply_theme())
        look.add(theme)
        codes = list(LANGUAGE_NAMES)
        look.add(_choice(tr("Langue"), "language", [tr("Comme le système")] + [LANGUAGE_NAMES[c] for c in codes[1:]],
                         codes, tr("Appliquée au prochain démarrage")))
        page.add(look)
        start = Adw.PreferencesGroup(title=tr("Démarrage"))
        auto = Adw.SwitchRow(title=tr("Lancer à l'ouverture de session"), active=autostart.enabled(),
                             subtitle=tr("Sans fenêtre, avec son icône dans la barre du haut : les alertes arrivent "
                                         "et Mentor peut piloter la maison"))
        auto.connect("notify::active", lambda r, *_: autostart.set_enabled(r.get_active()))
        start.add(auto)
        page.add(start)
        bat = Adw.PreferencesGroup(title=tr("Batteries"))
        spin = Adw.SpinRow.new_with_range(5, 50, 5)
        spin.set_title(tr("Batterie faible en dessous de"))
        spin.set_subtitle(tr("En pourcentage"))
        spin.set_value(settings["battery_low"])
        spin.connect("notify::value", lambda r, *_: settings.__setitem__("battery_low", int(r.get_value())))
        bat.add(spin)
        page.add(bat)
        return page

    def _devices(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title=tr("Appareils"), icon_name="euryclee-device-symbolic", name="devices")
        home = getattr(self.main, "home", None)
        fileg = Adw.PreferencesGroup(title=tr("Fichier des appareils"),
                                     description=tr("Copie privée du devices.json de tinytuya (clés locales)"))
        n = len([d for d in home.devices if not d.is_gateway]) if home else 0
        row = Adw.ActionRow(title=store.devices_path() if home else tr("Aucun fichier importé"),
                            subtitle=ntr("{n} appareil", "{n} appareils", n).format(n=n) if home else "")
        row.set_use_markup(False)
        imp = Gtk.Button(label=tr("Importer…"), valign=Gtk.Align.CENTER)
        imp.set_tooltip_text(tr("Après avoir ajouté ou réappairé des appareils, refaire le devices.json puis "
                                "l'importer ici"))
        imp.connect("clicked", lambda *_: (self.close(), self.main.choose_file()))
        row.add_suffix(imp)
        fileg.add(row)
        if home:
            from ..backend import store as st
            creds = st.cloud_credentials() is not None
            up = Adw.ActionRow(title=tr("Mettre à jour depuis le cloud"),
                               subtitle=tr("Nouveaux appareils, appareils réappairés ou retirés, sans relancer le "
                                           "wizard ; avec les clés de l'API cloud (plus bas)") if creds
                               else tr("Il faut d'abord importer les clés de l'API cloud (plus bas)"))
            ub = Gtk.Button(label=tr("Mettre à jour"), valign=Gtk.Align.CENTER, sensitive=creds)
            ub.connect("clicked", lambda *_: (self.close(), self.main.refresh_from_cloud()))
            up.add_suffix(ub)
            self.cloud_refresh_button = ub
            fileg.add(up)
            forget = Adw.ActionRow(title=tr("Oublier les appareils"),
                                   subtitle=tr("Efface la copie du fichier, les adresses et le dernier état connu"))
            fb = Gtk.Button(label=tr("Oublier…"), valign=Gtk.Align.CENTER, css_classes=["destructive-action"])
            fb.connect("clicked", lambda *_: self._forget())
            forget.add_suffix(fb)
            fileg.add(forget)
        page.add(fileg)
        if home:
            wifi = [d for d in home.roots() if not any(c.parent == d.id for c in home.devices)]
            if wifi:
                g = Adw.PreferencesGroup(title=tr("Adresses des appareils Wi-Fi"),
                                         description=tr("Trouvées toutes seules sur le réseau ; à taper seulement si "
                                                        "votre box bloque les annonces"))
                for d in wifi:
                    e = Adw.EntryRow(title=shown(texts.name_of(d)))
                    e.set_text(d.ip)
                    e.set_show_apply_button(True)
                    e.connect("apply", lambda e, d=d: self._address(d, e))
                    g.add(e)
                page.add(g)
            page.add(self._cloud())
            page.add(self._xiaomi())
            hid = Adw.PreferencesGroup(title=tr("Tuiles masquées"))
            show = Adw.SwitchRow(title=tr("Afficher les tuiles masquées"), active=settings["show_hidden"])
            show.connect("notify::active", lambda r, *_: settings.__setitem__("show_hidden", r.get_active()))
            hid.add(show)
            for dev_id in settings["hidden"]:
                d = home.by_id.get(dev_id)
                if d is None:
                    continue
                r = Adw.ActionRow(title=shown(texts.name_of(d)), subtitle=texts.tab_title(d.tab))
                r.set_use_markup(False)
                b = Gtk.Button(label=tr("Réafficher"), valign=Gtk.Align.CENTER)
                b.connect("clicked", lambda b, d=d, r=r: (self.main.set_hidden(d, False), hid.remove(r)))
                r.add_suffix(b)
                hid.add(r)
            page.add(hid)
        return page

    def _xiaomi(self) -> Adw.PreferencesGroup:
        """Aspirateurs Xiaomi en local (miIO) : onglet « Aspirateur » dès qu'il y en a un."""
        g = Adw.PreferencesGroup(title=tr("Aspirateurs Xiaomi"),
                                 description=tr("En local, avec le token de l'aspirateur"))
        add = Gtk.Button(label=tr("Ajouter…"), valign=Gtk.Align.CENTER, css_classes=["flat"])
        add.connect("clicked", lambda *_: self._add_vacuum())
        g.set_header_suffix(add)
        self.xiaomi_group = g
        self._xiaomi_rows: list = []
        self._fill_xiaomi()
        return g

    def _fill_xiaomi(self):
        from ..backend import vacuum as vb
        for r in self._xiaomi_rows:
            self.xiaomi_group.remove(r)
        self._xiaomi_rows = []
        configs = vb.load_configs()
        for c in configs:
            r = Adw.ActionRow(subtitle=f"{c.ip} · {c.model}")
            r.set_use_markup(False)
            r.set_title(c.name)
            b = Gtk.Button(label=tr("Retirer"), valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda b, c=c: self._remove_vacuum(c))
            r.add_suffix(b)
            self.xiaomi_group.add(r)
            self._xiaomi_rows.append(r)
        if not configs:
            r = Adw.ActionRow(title=tr("Aucun aspirateur"), subtitle=tr("Pris en charge : Xiaomi X20+"))
            self.xiaomi_group.add(r)
            self._xiaomi_rows.append(r)

    def _add_vacuum(self):
        from .vacuum import AddVacuumDialog
        self.add_vacuum_dialog = AddVacuumDialog(self, self._vacuums_changed)
        self.add_vacuum_dialog.present()

    def _remove_vacuum(self, c):
        from ..backend import vacuum as vb
        vb.save_configs([x for x in vb.load_configs() if x.ip != c.ip])
        self._vacuums_changed()

    def _vacuums_changed(self):
        self._fill_xiaomi()
        if self.main is not None:
            self.main.reload_vacuums()

    def _cloud(self) -> Adw.PreferencesGroup:
        """Clés de l'API cloud (onglet Scènes) et fin de l'essai gratuit, que Tuya ne donne pas par l'API : notée
        ici, rappelée en tête de l'onglet."""
        from ..backend import store as st
        from .scenes import open_iot, trial_text
        g = Adw.PreferencesGroup(title=tr("API cloud"),
                                 description=tr("Pour l'onglet Scènes (s'il est activé dans les Fonctionnalités) et "
                                                "la mise à jour de la liste des appareils ; rien d'autre ne passe "
                                                "par Internet"))
        creds = st.cloud_credentials()
        keys = Adw.ActionRow(title=tr("Clés du projet iot.tuya.com"),
                             subtitle=(tr("Importées · région {region}").format(region=creds.region) if creds
                                       else tr("Pas encore importées (tinytuya.json)")))
        b = Gtk.Button(label=tr("Importer…"), valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: (self.close(), self.main.choose_cloud_file()))
        keys.add_suffix(b)
        g.add(keys)
        from .scenes import parse_date
        end = Adw.EntryRow(title=tr("Fin de l'essai gratuit (JJ/MM/AAAA)"))
        saved = parse_date(settings["trial_end"]) if isinstance(settings["trial_end"], str) else None
        end.set_text(saved.strftime("%d/%m/%Y") if saved else "")
        info = Adw.ActionRow(title=tr("Renouveler l'essai sur iot.tuya.com"), activatable=True)
        info.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
        info.connect("activated", lambda *_: open_iot(self))

        def show():
            text, _mood = trial_text()
            info.set_subtitle(text or tr("Tuya prévient par courriel avant la fin ; notez la date ci-dessus"))

        def changed(e):
            """Gardée dès qu'elle est valide, sans bouton à valider (vu chez Tof : rien n'était retenu)."""
            text = e.get_text().strip()
            date = parse_date(text) if text else None
            if text and date is None:
                e.add_css_class("error")
                return
            e.remove_css_class("error")
            settings["trial_end"] = date.isoformat() if date else ""
            show()
        end.connect("changed", changed)
        g.add(end)
        g.add(info)
        show()
        return g

    def _address(self, d, entry):
        text = entry.get_text().strip()
        try:
            ipaddress.ip_address(text)
        except ValueError:
            entry.add_css_class("error")
            return
        entry.remove_css_class("error")
        self.main.set_address(d.id, text)

    def _forget(self):
        def answer(r):
            if r == "forget":
                store.forget_devices()
                self.close()
                self.main.load()
        alert(self, tr("Oublier tous les appareils ?"),
              tr("Euryclée revient à la page d'accueil ; il faudra réimporter le devices.json."),
              (("cancel", tr("Annuler")), ("forget", tr("Oublier"))), default="cancel", destructive="forget",
              callback=answer)

    def _features(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title=tr("Fonctionnalités"), icon_name="application-x-addon-symbolic",
                                   name="features")
        group = Adw.PreferencesGroup(description=tr("Chaque fonctionnalité s'active ou se coupe tout de "
                                                    "suite, sans redémarrer Euryclée"))
        self.feature_rows = {}
        for f in features.FEATURES:
            row = Adw.SwitchRow(title=f.title, subtitle=f.description, active=features.enabled(f.id))
            row.add_prefix(Gtk.Image(icon_name=f.icon))
            if features.blocked(f.id):
                row.set_active(False)
                row.set_subtitle(f.description + "\n⚠ " + f.missing)
                row.set_sensitive(False)
            row.connect("notify::active", lambda r, *_, fid=f.id: features.set_enabled(fid, r.get_active()))
            self.feature_rows[f.id] = row
            group.add(row)
        page.add(group)
        return page
