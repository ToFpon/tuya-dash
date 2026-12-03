"""Fabrique les icônes couleur des groupes (data/icons/hicolor/scalable/apps/euryclee-group*.svg) à partir des
icônes des appareils (jeu « Smart Home Icons » de Darkwing et nos dessins du même style) : deux objets derrière, un
devant, chacun avec sa propre ombre. Lampes, interrupteurs, prises ; mélange = interrupteur, prise et ampoule.

    python3.12 tools/group_icons.py
"""

import os
import re

APPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "icons", "hicolor",
                    "scalable", "apps")
GROUPS = {   # icône du groupe → (gauche, droite, devant)
    "euryclee-group-lights": ("light", "light", "light"),
    "euryclee-group-switches": ("switch", "switch", "switch"),
    "euryclee-group-plugs": ("plug", "plug", "plug"),
    "euryclee-group": ("switch", "plug", "light"),
}
# (centre x, bas y, échelle) de chaque place, dans un carré de 128 × 130 ; les objets carrés (interrupteur, prise)
# plus petits et plus écartés : sinon ceux de derrière disparaissaient
TALL = {"light"}


def place(i: int, name: str) -> tuple[float, float, float]:
    if name in TALL:
        return ((36, 92, 0.58), (92, 92, 0.58), (64, 124, 0.72))[i]
    return ((32, 80, 0.48), (96, 80, 0.48), (64, 122, 0.6))[i]


def piece(name: str, prefix: str) -> tuple[str, str, float, float]:
    """(defs, dessin, largeur, hauteur) d'une icône, identifiants préfixés."""
    text = open(os.path.join(APPS, f"euryclee-{name}.svg"), encoding="utf-8").read()
    w, h = (float(x) for x in re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', text).groups())
    ids = re.findall(r'id="([^"]+)"', text)
    for i in sorted(ids, key=len, reverse=True):
        text = text.replace(f'id="{i}"', f'id="{prefix}{i}"').replace(f"url(#{i})", f"url(#{prefix}{i})")
    defs = re.search(r"<defs>(.*)</defs>", text, re.S).group(1)
    body = re.search(r"<svg[^>]*>(.*)<defs>", text, re.S).group(1)
    return defs, body, w, h


def build(parts) -> str:
    defs, bodies = [], []
    for i, name in enumerate(parts):
        cx, bottom, s = place(i, name)
        d, body, w, h = piece(name, f"p{i}_")
        defs.append(d)
        tx, ty = cx - w / 2 * s, bottom - h * s
        bodies.append(f'<g transform="translate({tx:.1f} {ty:.1f}) scale({s})">{body}</g>')
    return ('<svg width="128" height="130" viewBox="0 0 128 130" fill="none" xmlns="http://www.w3.org/2000/svg">\n'
            "<!-- fabriquée par tools/group_icons.py à partir des icônes des appareils -->\n"
            + "\n".join(bodies) + "\n<defs>" + "\n".join(defs) + "</defs>\n</svg>\n")


if __name__ == "__main__":
    for out, parts in GROUPS.items():
        with open(os.path.join(APPS, out + ".svg"), "w", encoding="utf-8") as f:
            f.write(build(parts))
        print(out)
