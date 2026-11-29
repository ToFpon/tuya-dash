"""Fenêtre « Raccourcis clavier » (Gtk.ShortcutsWindow, décrite en XML ; reprise d'Éos)."""

from __future__ import annotations

from xml.sax.saxutils import escape

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, Gtk  # noqa: E402

from ..i18n import tr  # noqa: E402


def _groups():
    return [
        (tr("Appareils"), [
            ("<Alt>1 <Alt>2 <Alt>3", tr("Aller à l'onglet 1, 2, 3…")),
            ("<Control>f", tr("Rechercher")),
            ("F5 <Control>r", tr("Relire tous les appareils")),
            ("<Control>o", tr("Importer un fichier devices.json")),
        ]),
        (tr("Fenêtre"), [
            ("<Control>comma", tr("Préférences")),
            ("F1 <Control>question", tr("Raccourcis clavier")),
            ("<Control>w", tr("Fermer la fenêtre")),
            ("<Control>q", tr("Quitter")),
        ]),
    ]


def shortcuts_window() -> Gtk.ShortcutsWindow:
    # max-height : tout sur UNE page (sur deux, GTK 4.14 écrit « GtkLabel reported min width -4 »)
    parts = ['<interface><object class="GtkShortcutsWindow" id="win"><property name="modal">1</property>'
             '<child><object class="GtkShortcutsSection"><property name="section-name">main</property>'
             '<property name="max-height">12</property>']
    for title, rows in _groups():
        parts.append(f'<child><object class="GtkShortcutsGroup"><property name="title">{escape(title)}</property>')
        for accel, text in rows:
            parts.append('<child><object class="GtkShortcutsShortcut">')
            parts.append(f'<property name="accelerator">{escape(accel)}</property>')
            parts.append(f'<property name="title">{escape(text)}</property></object></child>')
        parts.append('</object></child>')
    parts.append('</object></child></object></interface>')
    Gio.ThemedIcon.new("x")
    builder = Gtk.Builder.new_from_string("".join(parts), -1)
    return builder.get_object("win")
