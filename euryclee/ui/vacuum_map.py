"""Carte de l'aspirateur (cliquable : une pièce cliquée est choisie / retirée) et connexion au compte Xiaomi.

La carte vient de la dernière sauvegarde (backend/vacuum_maps.py) : le nettoyage par pièce marche sans le cloud ;
« Actualiser » la redemande par le compte Xiaomi (seul usage du cloud de Xiaomi, à la demande)."""

from __future__ import annotations

import datetime
import os
import math
import threading
from typing import Callable, Optional

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from ..backend import dreame_map as dm  # noqa: E402
from ..backend import xiaomi_cloud as xc  # noqa: E402
from ..i18n import decimal, tr  # noqa: E402
from .common import DialogWindow, combo_row  # noqa: E402


def room_label(room: dm.Room) -> str:
    if room.name:
        return room.name
    return {
        0: tr("Pièce {n}"), 1: tr("Salon"), 2: tr("Chambre"), 3: tr("Bureau"), 4: tr("Cuisine"),
        5: tr("Salle à manger"), 6: tr("Salle de bain"), 7: tr("Balcon"), 8: tr("Couloir"), 9: tr("Buanderie"),
        10: tr("Dressing"), 12: tr("Bureau"), 15: tr("Chambre"),
    }.get(room.type, tr("Pièce {n}")).format(n=room.id)


def mode_labels() -> list[str]:
    return [tr("Aspiration"), tr("Lavage"), tr("Aspiration et lavage")]


def water_labels() -> list[str]:
    return [tr("Niveau {n}").format(n=n) for n in (1, 2, 3)]


def run_bg(fn: Callable, done: Callable):
    def work():
        try:
            res, err = fn(), None
        except Exception as e:      # noqa: BLE001 — rendu à l'interface
            res, err = None, e
        GLib.idle_add(lambda: (done(res, err), False)[1])
    threading.Thread(target=work, daemon=True).start()



ZONE_RGB = (0.22, 1.0, 0.08)             # vert fluo des zones tracées

class MapView(Gtk.DrawingArea):
    """Carte dessinée (cairo), à la proportion de la carte ; pièces choisies vives, les autres pâlies."""

    def __init__(self, on_toggle: Callable[[int], None], on_zone: Optional[Callable[[tuple], None]] = None):
        super().__init__(hexpand=True, content_height=380)
        self.map: Optional[dm.MapData] = None
        self.selected: set = set()
        self.mode = "rooms"              # « rooms » : clic = pièce ; « zones » : glisser = rectangle
        self.zones: list = []            # rectangles (x1, y1, x2, y2) en cases de l'image
        self._drag = None                # rectangle en cours de tracé
        self._surface = None
        self.on_toggle = on_toggle
        self.on_zone = on_zone
        self.on_view_changed: Optional[Callable[[], None]] = None
        self.set_draw_func(self._draw)
        click = Gtk.GestureClick()
        click.connect("released", self._clicked)
        self.add_controller(click)
        # zoom à la molette (autour du pointeur) et déplacement en glissant (demande de Tof) : bouton gauche en mode
        # Pièces, bouton du milieu ou droit dans les deux modes (en mode Zones, le gauche trace les rectangles)
        self.zoom = 1.0
        self.pan = [0.0, 0.0]
        self._pointer = (0.0, 0.0)
        self._panning = None
        self._moved = False
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll.connect("scroll", self._scrolled)
        self.add_controller(scroll)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda _c, x, y: setattr(self, "_pointer", (x, y)))
        self.add_controller(motion)
        drag = Gtk.GestureDrag(button=0)
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)
        self.set_cursor(Gdk.Cursor.new_from_name("pointer"))

    def set_mode(self, mode: str):
        self.mode = mode
        self._drag = None
        self.set_cursor(Gdk.Cursor.new_from_name("crosshair" if mode == "zones" else "pointer"))
        self._surface = None
        self.queue_draw()

    def set_zones(self, zones: list):
        self.zones = list(zones)
        self.queue_draw()

    def _to_cells(self, x, y) -> tuple:
        scale, ox, oy = self._layout(self.get_width(), self.get_height())
        m = self.map
        return (max(0.0, min(m.width, (x - ox) / scale)), max(0.0, min(m.height, (y - oy) / scale)))

    MAX_ZOOM = 8.0

    def _scrolled(self, _controller, _dx, dy):
        if self.map is None or not dy:
            return False
        self.zoom_at(self._pointer, 1.25 ** (-dy))
        return True                       # la page ne défile pas pendant qu'on zoome sur la carte

    def zoom_at(self, point: tuple, factor: float):
        old = self.zoom
        new = max(1.0, min(self.MAX_ZOOM, old * factor))
        if new == old:
            return
        width, height = self.get_width(), self.get_height()
        scale, ox, oy = self._layout(width, height)
        x, y = point
        cx, cy = (x - ox) / scale, (y - oy) / scale           # case sous le pointeur : elle y reste
        self.zoom = new
        if new == 1.0:
            self.pan = [0.0, 0.0]
        else:
            base, bx, by = self._layout(width, height, raw=True)
            self.pan = [x - cx * base * new - bx, y - cy * base * new - by]
        self.queue_draw()
        if self.on_view_changed is not None:
            self.on_view_changed()

    def reset_view(self):
        self.zoom, self.pan = 1.0, [0.0, 0.0]
        self.queue_draw()
        if self.on_view_changed is not None:
            self.on_view_changed()

    def _drag_begin(self, gesture, x, y):
        if self.map is None:
            return
        button = gesture.get_current_button() if gesture is not None else 1
        self._moved = False
        if self.mode != "zones" or button != 1:
            if self.zoom > 1.0:
                self._panning = (x, y, list(self.pan))
                self.set_cursor(Gdk.Cursor.new_from_name("grabbing"))
            return
        cx, cy = self._to_cells(x, y)
        self._drag = [cx, cy, cx, cy]
        self._drag_start = (x, y)

    def _drag_update(self, gesture, dx, dy):
        if abs(dx) + abs(dy) > 4:
            self._moved = True
        if self._panning is not None:
            _x, _y, pan = self._panning
            self.pan = [pan[0] + dx, pan[1] + dy]
            self.queue_draw()
            return
        if self._drag is None:
            return
        x0, y0 = self._drag_start
        self._drag[2], self._drag[3] = self._to_cells(x0 + dx, y0 + dy)
        self.queue_draw()

    def _drag_end(self, gesture, dx, dy):
        if self._panning is not None:
            self._panning = None
            self.set_cursor(Gdk.Cursor.new_from_name("crosshair" if self.mode == "zones" else "pointer"))
            return
        if self._drag is None:
            return
        self._drag_update(gesture, dx, dy)
        x1, y1, x2, y2 = self._drag
        self._drag = None
        self.queue_draw()
        min_cells = dm.MIN_ZONE_MM / self.map.grid
        if abs(x2 - x1) >= min_cells and abs(y2 - y1) >= min_cells and self.on_zone is not None:
            self.on_zone((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)))

    def set_map(self, m: Optional[dm.MapData]):
        self.map = m
        self._surface = None
        self.zoom, self.pan = 1.0, [0.0, 0.0]
        if m is not None:
            self.set_content_height(max(240, min(520, int(560 * m.height / max(1, m.width)))))
        self.queue_draw()

    def set_live(self, robot: tuple, path: list):
        """Position et tracé du nettoyage en cours, sans toucher au zoom, à la sélection ni à l'image."""
        if self.map is None:
            return
        self.map.robot, self.map.path = robot, path
        self.queue_draw()

    def set_selected(self, selected: set):
        self.selected = set(selected)
        self._surface = None
        self.queue_draw()

    def _make_surface(self):
        m = self.map
        rgba = dm.rgba(m, frozenset(self.selected) if self.mode == "rooms" else frozenset())
        bgra = bytearray(len(rgba))
        bgra[0::4], bgra[1::4], bgra[2::4], bgra[3::4] = rgba[2::4], rgba[1::4], rgba[0::4], rgba[3::4]
        stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, m.width)
        if stride != m.width * 4:
            rows = bytearray(stride * m.height)
            for y in range(m.height):
                rows[y * stride:y * stride + m.width * 4] = bgra[y * m.width * 4:(y + 1) * m.width * 4]
            bgra = rows
        self._surface = cairo.ImageSurface.create_for_data(bgra, cairo.FORMAT_ARGB32, m.width, m.height, stride)

    def _layout(self, width, height, raw: bool = False):
        """(échelle, décalage x, décalage y) ; `raw` : sans le zoom ni le déplacement (carte entière centrée)."""
        m = self.map
        scale = min(width / m.width, height / m.height)
        ox = (width - m.width * scale) / 2
        oy = (height - m.height * scale) / 2
        if raw or self.zoom == 1.0:
            return scale, ox, oy
        return scale * self.zoom, ox + self.pan[0], oy + self.pan[1]

    def _draw(self, _area, cr, width, height):
        m = self.map
        if m is None:
            return
        if self._surface is None:
            self._make_surface()
        scale, ox, oy = self._layout(width, height)
        cr.save()
        cr.translate(ox, oy)
        cr.scale(scale, scale)
        cr.set_source_surface(self._surface, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_NEAREST)
        cr.paint()
        cr.restore()
        self._draw_path(cr, m, scale, ox, oy)
        # base et robot (le robot seulement si sa position est connue, orienté pendant un nettoyage)
        marks = [(m.charger, (0.25, 0.7, 0.35), 5, False)]
        if m.has_robot:
            marks.append((m.robot, (0.95, 0.95, 0.95), 7 if m.path else 6, bool(m.path)))
        for (x_mm, y_mm, angle), rgb, radius, heading in marks:
            x, y = self._point(m, x_mm, y_mm)
            if 0 <= x < m.width and 0 <= y < m.height:
                px, py = ox + x * scale, oy + y * scale
                cr.arc(px, py, radius, 0, 6.2832)
                cr.set_source_rgb(*rgb)
                cr.fill_preserve()
                cr.set_source_rgb(0.2, 0.2, 0.22)
                cr.set_line_width(1.5)
                cr.stroke()
                if heading:                       # trait vers l'avant (angle en degrés, y du robot vers le haut)
                    a = math.radians(angle)
                    cr.move_to(px, py)
                    cr.line_to(px + math.cos(a) * radius * 1.9, py - math.sin(a) * radius * 1.9)
                    cr.set_line_width(2.5)
                    cr.stroke()
        # zones tracées (et celle en cours)
        rects = [(z, str(i + 1)) for i, z in enumerate(self.zones)] if self.mode == "zones" else []
        if self._drag is not None:
            rects.append((self._drag, ""))
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        for (x1, y1, x2, y2), label in rects:
            rx, ry = ox + min(x1, x2) * scale, oy + min(y1, y2) * scale
            rw, rh = abs(x2 - x1) * scale, abs(y2 - y1) * scale
            # vert fluo (demande de Tof : le bleu se perdait sur les pièces), liseré sombre dessous : lisible
            # sur toutes les couleurs de pièces
            cr.rectangle(rx, ry, rw, rh)
            cr.set_source_rgba(*ZONE_RGB, 0.30)
            cr.fill_preserve()
            cr.set_dash([6, 4] if not label else [])
            cr.set_source_rgba(0, 0, 0, 0.55)
            cr.set_line_width(4.5)
            cr.stroke_preserve()
            cr.set_source_rgb(*ZONE_RGB)
            cr.set_line_width(2.5)
            cr.stroke()
            cr.set_dash([])
            if label:
                cr.set_font_size(14)
                ext = cr.text_extents(label)
                cr.arc(rx + 12, ry + 12, 10, 0, 6.2832)
                cr.set_source_rgb(*ZONE_RGB)
                cr.fill_preserve()
                cr.set_source_rgba(0, 0, 0, 0.55)
                cr.set_line_width(1.5)
                cr.stroke()
                cr.set_source_rgb(0, 0, 0)
                cr.move_to(rx + 12 - ext.width / 2 - ext.x_bearing, ry + 12 + ext.height / 2)
                cr.show_text(label)
        # noms des pièces
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12)
        for room in m.rooms.values():
            if room.cells < 40:
                continue
            text = room_label(room)
            ext = cr.text_extents(text)
            cx, cy = ox + room.center[0] * scale, oy + room.center[1] * scale
            x, y = cx - ext.width / 2 - ext.x_bearing, cy + ext.height / 2
            cr.set_source_rgba(1, 1, 1, 0.75)
            cr.rectangle(x + ext.x_bearing - 4, y + ext.y_bearing - 3, ext.width + 8, ext.height + 6)
            cr.fill()
            cr.set_source_rgb(0.12, 0.12, 0.14)
            cr.move_to(x, y)
            cr.show_text(text)

    # trait du chemin : bleu = aspiration, turquoise = lavage (seul ou avec l'aspiration) ; la bande nettoyée est
    # blanche translucide (les pièces ont déjà leurs couleurs : une bande colorée s'y perdait)
    PATH_COLORS = {dm.SWEEP: (0.11, 0.44, 0.85), dm.SWEEP_MOP: (0.05, 0.55, 0.55), dm.MOP: (0.05, 0.55, 0.55)}
    # largeur de la bande nettoyée = celle du robot (X20+ : ~35 cm) : le tracé est le chemin de son CENTRE, qui
    # reste à une demi-largeur des murs ; à 25 cm, la zone nettoyée s'arrêtait loin des bords (vu chez Tof)
    BAND_MM = 350

    @staticmethod
    def _point(m: dm.MapData, x_mm: float, y_mm: float) -> tuple:
        """Position dessinée (robot, tracé) : la case k couvre [k, k + 1[ et a son centre à k + ½ (dreame-vacuum,
        `to_img(original=True)` : origine décalée d'une demi-case)."""
        x, y = m.to_image(x_mm, y_mm)
        return x + 0.5, y + 0.5

    def _draw_path(self, cr, m: dm.MapData, scale: float, ox: float, oy: float):
        """Tracé du nettoyage en cours, comme dans Xiaomi Home : bande blanche translucide de la largeur du robot
        (ce qui est nettoyé), trait fin au milieu (son chemin, coloré selon le mode)."""
        if not m.path:
            return
        band = max(3.0, self.BAND_MM / m.grid * scale)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for width, alpha, white in ((band, 0.45, True), (max(1.5, scale * 0.7), 0.95, False)):
            for mode, pts in m.path:
                rgb = (1, 1, 1) if white else self.PATH_COLORS.get(mode, self.PATH_COLORS[dm.SWEEP])
                for i, (x_mm, y_mm) in enumerate(pts):
                    x, y = self._point(m, x_mm, y_mm)
                    (cr.move_to if i == 0 else cr.line_to)(ox + x * scale, oy + y * scale)
                cr.set_source_rgba(*rgb, alpha)
                cr.set_line_width(width)
                cr.stroke()
        cr.set_line_cap(cairo.LINE_CAP_BUTT)

    def _clicked(self, _gesture, _n, x, y):
        m = self.map
        if m is None or self.mode != "rooms" or self._moved:      # fin d'un déplacement : pas un clic
            self._moved = False
            return
        scale, ox, oy = self._layout(self.get_width(), self.get_height())
        rid = dm.room_at(m, (x - ox) / scale, (y - oy) / scale)
        if rid is not None:
            self.on_toggle(rid)


class LoginDialog:
    """Connexion au compte Xiaomi : identifiants, puis code de vérification ou captcha si Xiaomi les demande.
    `on_done(cloud)` une fois connecté (session gardée dans un fichier privé, jamais le mot de passe)."""

    SERVERS = [("de", "Europe"), ("cn", "中国 / China"), ("us", "United States"), ("ru", "Россия"),
               ("sg", "Singapore"), ("in", "India")]

    def __init__(self, parent, on_done: Callable[[xc.XiaomiCloud], None], cloud_class=xc.XiaomiCloud):
        self.on_done = on_done
        self.cloud_class = cloud_class
        self.cloud: Optional[xc.XiaomiCloud] = None
        self.step = "login"
        self.win = DialogWindow(title=tr("Compte Xiaomi"), content_width=480, content_height=520,
                                transient_for=parent)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=tr("Annuler"))
        cancel.connect("clicked", lambda *_: self.win.close())
        header.pack_start(cancel)
        self.go = Gtk.Button(label=tr("Se connecter"), css_classes=["suggested-action"])
        self.go.connect("clicked", lambda *_: self.next())
        header.pack_end(self.go)
        self.spinner = Gtk.Spinner()
        header.pack_end(self.spinner)
        view.add_top_bar(header)
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(description=tr(
            "Seulement pour la carte : l'aspirateur ne la donne pas en local. Le mot de passe n'est jamais gardé ; "
            "Euryclée garde une clé de session dans un fichier privé."))
        self.user = Adw.EntryRow(title=tr("Courriel, téléphone ou identifiant Xiaomi"))
        self.password = Adw.PasswordEntryRow(title=tr("Mot de passe"))
        self.server = combo_row(tr("Serveur"), [n for _c, n in self.SERVERS])
        for row in (self.user, self.password, self.server):
            g.add(row)
        page.add(g)
        self.code_group = Adw.PreferencesGroup(visible=False)
        self.captcha = Gtk.Picture(can_shrink=False, halign=Gtk.Align.CENTER, visible=False, margin_bottom=8)
        self.code_group.set_header_suffix(None)
        self.code = Adw.EntryRow(title=tr("Code"))
        self.code.connect("entry-activated", lambda *_: self.next())
        self.code_group.add(self.code)
        page.add(self.code_group)
        self.error = Gtk.Label(css_classes=["error"], wrap=True, margin_start=12, margin_end=12, margin_bottom=12)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.set_vexpand(True)
        box.append(page)
        box.append(self.captcha)
        box.append(self.error)
        view.set_content(box)
        self.win.set_child(view)

    def present(self):
        self.win.present()

    def _busy(self, busy: bool):
        self.go.set_sensitive(not busy)
        self.spinner.set_spinning(busy)
        if busy:
            self.error.set_label("")

    def _message(self, err) -> str:
        if isinstance(err, xc.CloudError):
            if err.code == "network":
                return tr("Pas de connexion aux serveurs de Xiaomi ({msg})").format(msg=err.msg)
            if err.code == "auth":
                return tr("Compte ou mot de passe refusé")
            if err.code == "2fa":
                return tr("Code refusé ou expiré ({msg})").format(msg=err.msg)
            return tr("Réponse inattendue de Xiaomi ({msg})").format(msg=err.msg)
        return str(err)

    def next(self):
        if self.step == "login":
            user, password = self.user.get_text().strip(), self.password.get_text()
            if not user or not password:
                self.error.set_label(tr("Donnez le compte et le mot de passe"))
                return
            self.cloud = self.cloud_class(self.SERVERS[self.server.get_selected()][0])
            self._busy(True)
            run_bg(lambda: self.cloud.login(user, password), self._logged)
        elif self.step == "captcha":
            code = self.code.get_text().strip()
            self._busy(True)
            run_bg(lambda: self.cloud.answer_captcha(self.user.get_text().strip(), self.password.get_text(), code),
                   self._logged)
        elif self.step == "2fa":
            code = self.code.get_text().strip()
            if not code:
                return
            self._busy(True)
            run_bg(lambda: (self.cloud.verify_code(code), "ok")[1], self._logged)

    def _logged(self, state, err):
        self._busy(False)
        if err is not None:
            self.error.set_label(self._message(err))
            return
        if state == "ok":
            try:
                self.cloud.save_session()
            except OSError:
                pass
            self.password.set_text("")
            self.win.close()
            self.on_done(self.cloud)
        elif state == "captcha":
            self.step = "captcha"
            self.code_group.set_visible(True)
            self.code_group.set_title(tr("Recopiez les caractères de l'image"))
            self.code.set_text("")
            try:
                tex = Gdk.Texture.new_from_bytes(GLib.Bytes.new(self.cloud.captcha_png or b""))
                self.captcha.set_paintable(tex)
                self.captcha.set_visible(True)
            except GLib.Error:
                self.captcha.set_visible(False)
            self.go.set_label(tr("Valider"))
        elif state == "2fa":
            self.step = "2fa"
            self._busy(True)
            run_bg(self.cloud.send_code, self._code_sent)

    def _code_sent(self, dest, err):
        self._busy(False)
        self.code_group.set_visible(True)
        self.captcha.set_visible(False)
        self.go.set_label(tr("Valider"))
        if err is not None:
            self.error.set_label(self._message(err))
            return
        self.code_group.set_title(tr("Xiaomi a envoyé un code à {dest}").format(dest=dest))
        self.code.set_text("")
        self.code.grab_focus()


class MapSection(Gtk.Box):
    """Carte + pièces + « Nettoyer les pièces choisies » dans la carte d'un aspirateur."""

    def __init__(self, page, card):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        from ..backend import vacuum_maps as vm
        self.vm = vm
        self.page, self.card = page, card
        self.map: Optional[dm.MapData] = None
        self.map_path = ""
        self.selected: set = set()
        self._save_id = 0
        self._quiet = False
        self._live_id = 0
        self._live_busy = False

        self.group = Adw.PreferencesGroup(title=tr("Carte et pièces"))
        tools = Gtk.Box(spacing=6)
        self.spinner = Gtk.Spinner()
        tools.append(self.spinner)
        self.refresh_button = Gtk.Button(icon_name="view-refresh-symbolic", css_classes=["flat"],
                                         tooltip_text=tr("Actualiser la carte (compte Xiaomi)"))
        self.refresh_button.connect("clicked", lambda *_: self.refresh())
        tools.append(self.refresh_button)
        menu = Gtk.MenuButton(icon_name="view-more-symbolic", css_classes=["flat"], tooltip_text=tr("Plus"))
        pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6,
                          margin_start=6, margin_end=6)
        for label, fn in ((tr("Ouvrir le dossier des sauvegardes"), self.open_backups),
                          (tr("Se déconnecter du compte Xiaomi"), self.logout)):
            b = Gtk.Button(label=label, css_classes=["flat"])
            b.get_child().set_xalign(0)
            b.connect("clicked", lambda b, fn=fn: (menu.popdown(), fn()))
            pop_box.append(b)
        menu.set_popover(Gtk.Popover(child=pop_box))
        tools.append(menu)
        self.group.set_header_suffix(tools)
        self.connect_row = Adw.ActionRow(
            title=tr("Afficher la carte et nettoyer pièce par pièce"),
            subtitle=tr("L'aspirateur ne donne sa carte que par votre compte Xiaomi ; ensuite, le nettoyage des "
                        "pièces passe en local"))
        b = Gtk.Button(label=tr("Se connecter…"), valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.login())
        self.connect_row.add_suffix(b)
        self.group.add(self.connect_row)
        self.append(self.group)

        self.view = MapView(self.toggle, self.add_zone)
        overlay = Gtk.Overlay(child=self.view)
        zoom_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, halign=Gtk.Align.END,
                           valign=Gtk.Align.START, margin_top=8, margin_end=8)
        for icon, tip, fn in (
                ("zoom-in-symbolic", tr("Zoomer (molette)"), lambda: self.view.zoom_at(self._center(), 1.5)),
                ("zoom-out-symbolic", tr("Dézoomer"), lambda: self.view.zoom_at(self._center(), 1 / 1.5)),
                ("zoom-fit-best-symbolic", tr("Carte entière"), lambda: self.view.reset_view())):
            zb = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["circular", "osd"])
            zb.connect("clicked", lambda _b, fn=fn: fn())
            zoom_box.append(zb)
        overlay.add_overlay(zoom_box)
        frame = Gtk.Frame(child=overlay, css_classes=["card"])
        self.map_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        modes = Gtk.Box(css_classes=["linked"], halign=Gtk.Align.CENTER, margin_bottom=6)
        self.rooms_mode = Gtk.ToggleButton(label=tr("Pièces"), active=True)
        self.zones_mode = Gtk.ToggleButton(label=tr("Zones"), group=self.rooms_mode)
        self.rooms_mode.connect("toggled", lambda b: b.get_active() and self.set_mode("rooms"))
        self.zones_mode.connect("toggled", lambda b: b.get_active() and self.set_mode("zones"))
        modes.append(self.rooms_mode)
        modes.append(self.zones_mode)
        self.map_box.append(modes)
        self.map_box.append(frame)
        self.date = Gtk.Label(css_classes=["dim-label", "caption"], xalign=0)
        self.map_box.append(self.date)
        self.append(self.map_box)

        self.rooms_group = Adw.PreferencesGroup(
            title=tr("Pièces"), description=tr("Cochez les pièces à nettoyer, ou cliquez dessus sur la carte"))
        self.append(self.rooms_group)
        self.room_rows: dict = {}
        self.mode = "rooms"
        self.zones: list = []            # rectangles en cases de l'image
        self.zone_rows: list = []
        self.zones_group = Adw.PreferencesGroup(
            title=tr("Zones"), description=tr("Tracez des rectangles sur la carte en glissant ({n} au plus)").format(
                n=dm.MAX_ZONES), visible=False)
        clear = Gtk.Button(label=tr("Tout effacer"), css_classes=["flat"], valign=Gtk.Align.CENTER)
        clear.connect("clicked", lambda *_: self.clear_zones())
        self.zones_group.set_header_suffix(clear)
        from .vacuum import suction_labels
        self.zone_suction = combo_row(tr("Aspiration"), suction_labels(), 1)
        self.zones_group.add(self.zone_suction)
        self.zone_passes = Adw.SpinRow.new_with_range(1, 2, 1)       # X20+ : 2 au plus, comme Xiaomi Home
        self.zone_passes.set_title(tr("Passages"))
        self.zones_group.add(self.zone_passes)
        self.append(self.zones_group)
        self.clean_button = Gtk.Button(label=tr("Nettoyer les pièces choisies"), halign=Gtk.Align.CENTER,
                                       css_classes=["pill", "suggested-action"])
        self.clean_button.connect("clicked", lambda *_: self.clean())
        self.append(self.clean_button)
        found = vm.latest()
        self.set_map(*(found if found else (None, "")))

    def _center(self) -> tuple:
        return self.view.get_width() / 2, self.view.get_height() / 2

    # ------------------------------------------------ carte
    def set_map(self, m: Optional[dm.MapData], path: str = ""):
        self.map, self.map_path = m, path
        has = m is not None and bool(m.rooms)
        self.connect_row.set_visible(not has)
        self.map_box.set_visible(has)
        self.rooms_group.set_visible(has and self.mode == "rooms")
        self.zones_group.set_visible(has and self.mode == "zones")
        if self.zones and (m is None or (m.left, m.top, m.width, m.height) != getattr(self, "_zones_frame", None)):
            self.zones = []                  # tracées sur une autre carte : elles ne veulent plus rien dire
            self._fill_zones()
        if m is not None:
            self._zones_frame = (m.left, m.top, m.width, m.height)
        self.clean_button.set_visible(has)
        self.refresh_button.set_visible(True)
        self.view.set_map(m if has else None)
        for row in self.room_rows.values():
            self.rooms_group.remove(row[0])
        self.room_rows = {}
        if not has:
            return
        stamp = os.path.basename(path)[6:21] if path else ""
        try:
            when = datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S").strftime("%d/%m/%Y %H:%M")
        except ValueError:
            when = ""
        self.date.set_label(tr("Carte du {when}").format(when=when) if when else "")
        self.selected &= set(m.rooms)

        def order(rid):
            cs = m.cleanset.get(rid)
            return (cs[3] if cs and len(cs) > 3 and isinstance(cs[3], int) else 99, rid)
        for rid in sorted(m.rooms, key=order):
            rs = dm.room_settings(m.cleanset.get(rid))
            row = Adw.ExpanderRow()
            row.set_use_markup(False)
            row.set_title(room_label(m.rooms[rid]))
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=rid in self.selected)
            check.connect("toggled", lambda c, rid=rid: None if self._quiet else self.toggle(rid, c.get_active()))
            row.add_prefix(check)
            from .vacuum import suction_labels
            mode = combo_row(tr("Mode"), mode_labels(), rs["mode"])
            mode.connect("notify::selected", lambda r, *_, rid=rid: self._setting(rid, "mode", r.get_selected()))
            row.add_row(mode)
            suction = combo_row(tr("Aspiration"), suction_labels(), rs["suction"])
            suction.connect("notify::selected", lambda r, *_, rid=rid: self._setting(rid, "suction", r.get_selected()))
            row.add_row(suction)
            water = combo_row(tr("Sortie d'eau pour le lavage"), water_labels(), rs["water"] - 1)
            water.connect("notify::selected", lambda r, *_, rid=rid: self._setting(rid, "water", r.get_selected() + 1))
            row.add_row(water)
            spin = Adw.SpinRow.new_with_range(1, 2, 1)
            spin.set_title(tr("Passages"))
            spin.set_value(rs["passes"])
            spin.connect("notify::value", lambda r, *_, rid=rid: self._setting(rid, "passes", int(r.get_value())))
            row.add_row(spin)
            self.rooms_group.add(row)
            self.room_rows[rid] = (row, check, {"mode": mode, "suction": suction, "water": water, "passes": spin})
            self._summary(rid)
        self._sync()

    def _setting(self, rid, key, value):
        """Réglage d'une pièce changé dans Euryclée : gardé, puis ENREGISTRÉ dans l'aspirateur 1 s après le dernier
        changement (Xiaomi Home les relit dans la carte de l'aspirateur)."""
        if self._quiet or self.map is None:
            return
        self.map.cleanset[rid] = dm.set_room_setting(self.map.cleanset.get(rid), key, value)
        self._summary(rid)
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(1000, self._save_cleanset)

    def _save_cleanset(self):
        self._save_id = 0
        if self.map is not None:
            self.page.command(self.card, "cleanset", dict(self.map.cleanset))
        return False

    def _summary(self, rid):
        from .vacuum import suction_labels
        from ..i18n import ntr
        rs = dm.room_settings(self.map.cleanset.get(rid))
        parts = [mode_labels()[rs["mode"]], suction_labels()[rs["suction"]]]
        if rs["mode"] != 0:
            parts.append(water_labels()[rs["water"] - 1])
        parts.append(ntr("{n} passage", "{n} passages", rs["passes"]).format(n=rs["passes"]))
        row, _check, widgets = self.room_rows[rid]
        row.set_subtitle(" · ".join(parts))
        widgets["water"].set_visible(rs["mode"] != 0)              # aspiration seule : pas d'eau

    def toggle(self, rid: int, on: Optional[bool] = None):
        on = (rid not in self.selected) if on is None else on
        if on:
            self.selected.add(rid)
        else:
            self.selected.discard(rid)
        self._sync()

    def _sync(self):
        self._quiet = True
        for rid, (_row, check, _w) in self.room_rows.items():
            check.set_active(rid in self.selected)
        self._quiet = False
        self.view.set_selected(self.selected)
        self.view.set_zones(self.zones)
        from ..i18n import ntr
        if self.mode == "zones":
            n = len(self.zones)
            label = ntr("Nettoyer {n} zone", "Nettoyer {n} zones", n).format(n=n) if n else tr("Nettoyer les zones")
        else:
            n = len(self.selected)
            label = (ntr("Nettoyer {n} pièce", "Nettoyer {n} pièces", n).format(n=n) if n
                     else tr("Nettoyer les pièces choisies"))
        self.clean_button.set_sensitive(n > 0 and self.card.state.online is True)
        self.clean_button.set_label(label)

    # ------------------------------------------------ zones
    def set_mode(self, mode: str):
        self.mode = mode
        self.view.set_mode(mode)
        self.rooms_group.set_visible(mode == "rooms" and bool(self.room_rows))
        self.zones_group.set_visible(mode == "zones")
        self._sync()

    def add_zone(self, rect: tuple):
        from .common import toast
        if len(self.zones) >= dm.MAX_ZONES:
            toast(self, tr("{n} zones au plus").format(n=dm.MAX_ZONES))
            return
        self.zones.append(rect)
        self._fill_zones()

    def remove_zone(self, index: int):
        if 0 <= index < len(self.zones):
            del self.zones[index]
            self._fill_zones()

    def clear_zones(self):
        self.zones = []
        self._fill_zones()

    def _fill_zones(self):
        for row in self.zone_rows:
            self.zones_group.remove(row)
        self.zone_rows = []
        m = self.map
        for i, (x1, y1, x2, y2) in enumerate(self.zones):
            w, h = (x2 - x1) * m.grid / 1000, (y2 - y1) * m.grid / 1000
            row = Adw.ActionRow(title=tr("Zone {n}").format(n=i + 1),
                                subtitle=tr("{w} × {h} m").format(w=decimal(w, 1), h=decimal(h, 1)))
            b = Gtk.Button(icon_name="user-trash-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER,
                           tooltip_text=tr("Retirer cette zone"))
            b.connect("clicked", lambda b, i=i: self.remove_zone(i))
            row.add_suffix(b)
            self.zones_group.add(row)
            self.zone_rows.append(row)
        self._sync()

    def default_water(self) -> int:
        """Eau des zones : la valeur la plus courante des réglages par pièce de l'appli, sinon le débit choisi."""
        values = [cs[1] for cs in (self.map.cleanset.values() if self.map else []) if len(cs) > 1
                  and isinstance(cs[1], int)]
        if values:
            return max(set(values), key=values.count)
        return self.card.state.values.get("mop_mode", 2)

    def zone_list(self) -> list:
        m = self.map
        out = []
        for x1, y1, x2, y2 in self.zones:
            ax, ay = dm.image_to_mm(m, x1, y2)        # coin bas gauche (y du robot vers le haut)
            bx, by = dm.image_to_mm(m, x2, y1)
            out.append((ax, ay, bx, by, int(self.zone_passes.get_value()), self.zone_suction.get_selected(),
                        self.default_water()))
        return out

    def selects(self) -> list:
        m = self.map
        out = []
        for rid in [r for r in self.room_rows if r in self.selected]:     # ordre de la liste = ordre de l'appli
            rs = dm.room_settings(m.cleanset.get(rid))
            out.append((rid, rs["passes"], rs["suction"], rs["water"] + 1))   # eau gardée avec un cran de décalage
        return out

    # statuts du X20+ : 1 aspire, 7 lave le sol, 12 aspire et lave = nettoyage en cours ; 2 en attente, 6 en charge,
    # 8 sèche la serpillière, 13 chargé = de retour, nettoyage fini
    CLEANING = {1, 7, 12}
    BACK = {2, 6, 8, 13}

    def clean(self):
        if self.mode == "zones":
            zones = self.zone_list()
            if zones:
                self.launched = ("zones", list(self.zones))
                self.seen_cleaning = False
                self.page.command(self.card, "zones", zones)
            return
        selects = self.selects()
        if selects:
            self.launched = ("rooms", set(self.selected))
            self.seen_cleaning = False
            self.page.command(self.card, "rooms", selects)

    # robot en mouvement (nettoyage, retour à la base, vers le lavage, cartographie, nettoyage à distance)
    LIVE = {1, 5, 7, 10, 11, 12, 23}
    LIVE_SECONDS = 8

    def _sync_live(self, status):
        """Suivi en direct (demande de Tof, comme Xiaomi Home) : pendant que le robot bouge, la carte du moment est
        redemandée toutes les LIVE_SECONDS secondes (par le compte Xiaomi, sans sauvegarde) pour sa position et le
        tracé ; seulement si la carte est affichée. Une dernière fois à l'arrêt (tracé final)."""
        live = status in self.LIVE and self.map is not None and bool(self.map.rooms) and self._cloud() is not None
        if live and not self._live_id:
            self._live_id = GLib.timeout_add_seconds(self.LIVE_SECONDS, self._live_tick)
            self._live_tick()
        elif not live and self._live_id:
            GLib.source_remove(self._live_id)
            self._live_id = 0
            self._live_tick(force=True)

    def _cloud(self):
        if self.page.cloud is None:
            self.page.cloud = xc.XiaomiCloud.from_saved()
        return self.page.cloud

    def _live_tick(self, force: bool = False):
        if self._live_busy or (not force and not self.get_mapped()):
            return True
        cloud = self._cloud()
        if cloud is None:
            return True
        c = self.card.config
        port = int(os.environ.get("EURYCLEE_MIIO_PORT") or 54321)
        self._live_busy = True
        run_bg(lambda: self.vm.fetch(cloud, c.ip, c.token, c.model, wait=self.LIVE_WAIT, port=port, save=False),
               self._live_fetched)
        return True

    LIVE_WAIT = 2.0

    def _live_fetched(self, res, err):
        self._live_busy = False
        if err is not None or res is None:
            return                           # pas de message : le suivi réessaie au prochain tour
        m = res[0]
        cur = self.map
        if cur is None:
            return
        if (m.left, m.top, m.width, m.height, m.grid) == (cur.left, cur.top, cur.width, cur.height, cur.grid):
            self.view.set_live(m.robot, m.path)
        elif not self.zones:
            self.set_map(m, self.map_path)   # le robot a agrandi la carte : on la reprend entière

    def stop_live(self):
        if self._live_id:
            GLib.source_remove(self._live_id)
            self._live_id = 0

    def state_changed(self, status):
        """Pièces décochées toutes seules quand le nettoyage lancé d'ici est fini (demande de Tof) : le robot a
        nettoyé puis est revenu (en charge, séchage, en attente). Suivi en direct de la carte (`_sync_live`)."""
        self._sync_live(status)
        launched = getattr(self, "launched", None)
        if not launched:
            return
        if status in self.CLEANING:
            self.seen_cleaning = True
        elif status in self.BACK and self.seen_cleaning:
            kind, what = launched
            if kind == "rooms":
                self.selected -= what
            else:
                self.zones = [z for z in self.zones if z not in what]
                self._fill_zones()
            self.launched = None
            self._sync()

    # ------------------------------------------------ compte Xiaomi
    def login(self, then_refresh: bool = True):
        dlg = LoginDialog(self.get_root(), lambda cloud: self._logged(cloud, then_refresh),
                          cloud_class=getattr(self.page, "cloud_class", xc.XiaomiCloud))
        self.page.login_dialog = dlg
        dlg.present()

    def _logged(self, cloud, then_refresh):
        self.page.cloud = cloud
        if then_refresh:
            self.refresh()

    def refresh(self):
        cloud = self.page.cloud or xc.XiaomiCloud.from_saved()
        if cloud is None:
            self.login()
            return
        self.page.cloud = cloud
        c = self.card.config
        port = int(os.environ.get("EURYCLEE_MIIO_PORT") or 54321)
        self.spinner.set_spinning(True)
        self.refresh_button.set_sensitive(False)
        run_bg(lambda: self.vm.fetch(cloud, c.ip, c.token, c.model, port=port), self._fetched)

    def _fetched(self, res, err):
        from .common import toast
        self.spinner.set_spinning(False)
        self.refresh_button.set_sensitive(True)
        if err is not None:
            if isinstance(err, xc.CloudError) and err.code == "auth":
                self.page.cloud = None
                xc.XiaomiCloud.forget()
                toast(self, tr("Session Xiaomi expirée : reconnectez-vous"))
                self.login()
            elif isinstance(err, xc.CloudError):
                toast(self, tr("Carte pas reçue ({msg})").format(msg=err.msg or err.code))
            else:
                toast(self, tr("Carte illisible ({msg})").format(msg=str(err)))
            return
        m, path = res
        self.set_map(m, path)
        toast(self, tr("Carte à jour, sauvegardée"))

    def logout(self):
        from .common import toast
        xc.XiaomiCloud.forget()
        self.page.cloud = None
        toast(self, tr("Déconnecté du compte Xiaomi (les cartes sauvegardées restent)"))

    def open_backups(self):
        from gi.repository import Gio
        os.makedirs(self.vm.maps_dir(), mode=0o700, exist_ok=True)
        try:
            Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(self.vm.maps_dir()).get_uri(), None)
        except GLib.Error:
            pass
