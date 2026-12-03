# Euryclée

A modern dashboard for your Tuya and Smart Life devices, **100 % local**: lights, switches, plugs, sensors,
alarms and buttons, plus a Xiaomi robot vacuum, controlled on your own network, without the Tuya cloud. GTK4 / libadwaita, for GNOME.

![Euryclée](docs/captures/lumieres.png)

- **One tab per kind of device**: Lights, Switches, Plugs, Sensors, Security, Buttons.
- **Zigbee gateways and Wi-Fi devices** (protocols 3.1 to 3.5): one connection per gateway, kept open; changes
  made elsewhere (a wall switch, the Smart Life app, a door opened) show up at once.
- **Lights**: brightness, warm ↔ cool white, colour (hue, saturation, presets) for RGB strips.
- **Light groups**, local (the + button of the Lights tab): one switch and one brightness for several lights,
  switch buttons or plugs; Mentor understands them by their name.
- **Plugs**: live power, voltage, current, total consumption.
- **Sensors**: doors and windows, temperature and humidity, smoke, siren, alarm remotes, buttons (last press).
- **Alerts**: smoke, SOS, siren, low batteries, and (optional) every door opened.
- **In the background**: an icon in the top bar (turn off all lights, show the window, quit); closing the window
  only hides it, so alerts keep coming. Optionally started when you log in (Preferences → General).
- **D-Bus commands** for scripts and for Mentor, the voice assistant: switch a device on or off, set a brightness,
  start the vacuum or clean rooms by name, run a scene (`io.github.euryclee.Control`, see `euryclee/control.py`).
- **Settings stored in the device** (in its details, when it has them): indicator light, state after a power cut,
  child lock.
- Rename devices and multi-gang switch buttons, hide tiles, search, light and dark themes.
- **Optional Scenes tab** (off by default, the only part that uses the Internet): run your Smart Life scenes and
  turn your automations on or off, through the Tuya cloud API, with the keys of the `tinytuya.json` made by the
  same wizard. Each device's details then list the scenes and automations it is part of.
- **Xiaomi robot vacuum, locally** (Xiaomi X20+, `xiaomi.vacuum.c102gl`): state, battery, clean / stop / back to
  dock / locate, suction, mop water flow, dock actions, parts life. Needs the vacuum's token, fetched once with your
  Xiaomi account (for example with “Xiaomi Cloud Tokens Extractor”); after that, everything stays on your network.
- **Vacuum map, rooms and zones**: the map comes through your Xiaomi account (the vacuum does not give it locally),
  only when you ask; it is backed up on your computer, then room cleaning and zones drawn on the map are sent locally.
  Settings per room (mode, suction, water, passes) are saved in the vacuum, as in Xiaomi Home; zoom with the wheel.

![The vacuum: map and chosen rooms](docs/captures/aspirateur.png)

Website: https://tofmicro.pages-perso.free.fr/Euryclee/

## Getting the devices file (once)

Euryclée needs the `devices.json` made by [tinytuya](https://github.com/jasonacox/tinytuya): it holds the
**local keys** of your devices.

1. `pip install tinytuya` (or `pipx install tinytuya`)
2. Create a project on [iot.tuya.com](https://iot.tuya.com) and link your Smart Life / Tuya account to it
3. `python3 -m tinytuya wizard`, answer its questions: `devices.json` is written in the current folder
4. In Euryclée, “Choose the devices.json file…” (a `snapshot.json` next to it fills in the Wi-Fi addresses)

Euryclée keeps a private copy (readable by you only). After that, nothing goes through the Internet.
**Never publish your devices.json**: anyone on your network could control your devices with it.

## Install

Ubuntu 24.04 / 26.04, Zorin OS 18, Linux Mint 22:

```sh
sudo add-apt-repository ppa:nourpon/euryclee
sudo apt update && sudo apt install euryclee
```

Other Debian-based distributions (Debian 13…): the .deb of the GitHub Releases, `sudo apt install ./euryclee_*_all.deb`.

From the sources: `bin/euryclee` (needs python3-gi, python3-cryptography, GTK 4.14, libadwaita 1.5).

## Credits

The local Tuya protocol is [tinytuya](https://github.com/jasonacox/tinytuya) by Jason A. Cox (MIT), shipped
in `euryclee/vendor/tinytuya` (no Ubuntu package).

The Xiaomi account login and the robot vacuum map format are adapted from
[dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) by Tasshack (MIT).

The colour icons of the light, plug and gateway come from the free “Smart Home Icons” set by Darkwing
(https://ui8.net/darkwing); the other device icons were drawn in the same style for Euryclée.

## License

GPL-3.0-or-later.

---

# Euryclée (français)

Un tableau de bord moderne pour vos appareils Tuya et Smart Life, **100 % local** : lumières, interrupteurs,
prises, capteurs, alarmes et boutons, plus un aspirateur robot Xiaomi, pilotés sur votre réseau, sans le cloud de Tuya.

- **Un onglet par sorte d'appareil** : Lumières, Interrupteurs, Prises, Capteurs, Sécurité, Boutons.
- **Passerelles Zigbee et appareils Wi-Fi** (protocoles 3.1 à 3.5) : une connexion par passerelle, gardée
  ouverte ; un changement fait ailleurs (interrupteur mural, appli Smart Life, porte ouverte) s'affiche aussitôt.
- **Lumières** : luminosité, blanc chaud ↔ froid, couleur (teinte, saturation, couleurs toutes prêtes).
- **Groupes de lumières**, en local (bouton + de l'onglet Lumières) : un interrupteur et une luminosité pour
  plusieurs lampes, touches d'interrupteur ou prises ; Mentor les comprend par leur nom.
- **Prises** : puissance en direct, tension, courant, consommation totale.
- **Capteurs** : portes et fenêtres, température et humidité, fumée, sirène, télécommandes d'alarme, boutons.
- **Alertes** : fumée, SOS, sirène, batteries faibles, et (en option) chaque ouverture.
- **En arrière-plan** : une icône dans la barre du haut (éteindre toutes les lumières, afficher la fenêtre,
  quitter) ; fermer la fenêtre la cache seulement, les alertes continuent d'arriver. Lancement à l'ouverture de
  session au choix (Préférences → Général).
- **Commandes D-Bus** pour vos scripts et pour Mentor, l'assistant vocal : allumer ou éteindre un appareil, régler
  une luminosité, lancer l'aspirateur ou nettoyer des pièces par leur nom, lancer une scène
  (`io.github.euryclee.Control`, voir `euryclee/control.py`).
- **Réglages enregistrés dans l'appareil** (dans ses détails, s'il les a) : voyant, état après une coupure de
  courant, verrouillage enfant.
- **Onglet Scènes, en option** (coupé par défaut, la seule partie qui passe par Internet) : lancer vos scènes Smart
  Life, activer ou couper vos automatisations, par l'API cloud de Tuya (clés du `tinytuya.json`). Les détails de
  chaque appareil montrent alors les scènes et automatisations où il apparaît.
- **Aspirateur robot Xiaomi, en local** (Xiaomi X20+, `xiaomi.vacuum.c102gl`) : état, batterie, nettoyer / arrêter /
  retour à la base / localiser, aspiration, débit d'eau, actions de la station, usure des pièces. Il faut le token de
  l'aspirateur, récupéré une fois avec votre compte Xiaomi (par exemple avec « Xiaomi Cloud Tokens Extractor ») ;
  ensuite, tout reste sur votre réseau.
- **Carte de l'aspirateur, pièces et zones** : la carte vient de votre compte Xiaomi (l'aspirateur ne la donne pas en
  local), seulement quand vous le demandez ; elle est sauvegardée sur votre ordinateur, puis le nettoyage des pièces
  et des zones tracées sur la carte part en local. Les réglages par pièce (mode, aspiration, eau, passages) sont
  enregistrés dans l'aspirateur, comme dans Xiaomi Home ; zoom à la molette.

Le fichier `devices.json` se fait une fois avec tinytuya (`python3 -m tinytuya wizard`, compte gratuit sur
iot.tuya.com). **Ne jamais le publier** : il contient les clés locales de vos appareils.

| Capteurs | Détails d'un bandeau RGB | Accueil |
|---|---|---|
| ![Capteurs](docs/captures/capteurs.png) | ![Détails](docs/captures/details.png) | ![Accueil](docs/captures/accueil.png) |

![L'aspirateur : carte, pièces choisies](docs/captures/aspirateur.png)

```sh
sudo add-apt-repository ppa:nourpon/euryclee
sudo apt update && sudo apt install euryclee
```

Depuis les sources : `bin/euryclee`.
