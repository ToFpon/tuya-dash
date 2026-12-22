# Euryclée — notes de travail

Tableau de bord LOCAL des appareils Tuya / Smart Life (passerelle Zigbee + enfants, appareils Wi-Fi), en GTK4 /
libadwaita, en Python, dans la famille d'Odysseus, Ithaca, Nausicaa, Calypso, Télémaque, Sirène, Argos, Éos et
Phémios (même ossature : i18n, réglages, fonctionnalités, vrais dialogues, tests ; reprise d'Éos). Dépôt
`ToFpon/tuya-dash`. Idée de Tof : il pilote déjà une prise Zigbee par tinytuya (seuils de charge du portable,
service « Lola », qui reste à part) ; un vrai tableau de bord moderne, onglets par catégorie (pas de pièces pour l'instant).
Nom (choix de Tof) : Euryclée, la nourrice d'Ulysse, gardienne de la maison, qui en tient les clés.

## Règles

- Répondre à Tof en français, tutoiement, avis francs. Messages de commit en français.
- Dossiers des dépôts chez Tof (la casse compte, dans les commandes à lui donner) : ~/argos, ~/Calypso, ~/Ithaca,
  ~/Nausicaa, ~/Odysseus, ~/Sirene, ~/Telemaque, ~/Eos, ~/Phemios, ~/tuya-dash (cloné par `git clone
  https://github.com/ToFpon/tuya-dash ~/tuya-dash`). Toujours donner les commandes complètes, `git pull` compris.
- Cible : Zorin OS 18.1 (Ubuntu 24.04, GNOME 46, X11, GTK 4.14, libadwaita 1.5, Python 3.12). Pas d'API plus
  récente (pas d'Adw.Dialog, Adw.AlertDialog, Adw.ButtonRow, Adw.Spinner…). Paquets apt seulement.
- TOUT EN LOCAL (exigence de Tof) : jamais le cloud de Tuya, SAUF l'onglet « Scènes » (fonctionnalité
  `cloud_scenes`, coupée par défaut, exception voulue par Tof : lister / lancer les scènes, lister / activer / couper
  les automatisations — PAS d'éditeur, Smart Life le fait) et le bouton « Mettre à jour depuis le cloud » (liste
  des appareils, à la demande seulement, demande de Tof). tinytuya est EMBARQUÉ (`euryclee/vendor/tinytuya`,
  1.21.2, MIT, pas de paquet dans Ubuntu 24.04 ; retirés : Contrib, scanner, wizard, cli — colorama / requests) ;
  seule dépendance : python3-cryptography. Ne pas le modifier (mise à jour = remplacer le dossier).
- SECRETS : un devices.json contient les clés locales. Jamais dans le dépôt ni dans un test (sample.py = fausses
  clés). Les fichiers de Tof (zip « Tuya_Batterie ») restent hors du dépôt.
- Travail directement sur main. Publier seulement sur « on publie ».
- Le `python3` du bac à sable n'a pas `gi` : utiliser `python3.12`.
- Tout texte visible passe par `tr()` / `ntr()`. Après modification : `python3.12 tools/update-pot.py` (le dossier
  vendor est exclu), compléter `data/locale/en.po` et `de.po`, puis `msgfmt -c --statistics` et `msgcmp`.
- Dialogues : de vraies fenêtres (`common.AlertDialog`, `common.DialogWindow`, `Adw.PreferencesWindow`,
  `Adw.AboutWindow`). Thème : `data/base.css` ne fait que de la mise en page, couleurs du thème (@accent_bg_color,
  @error_bg_color, @warning_bg_color) ; seules exceptions : l'arc-en-ciel du curseur « Teinte » et le dégradé chaud
  → froid du curseur « Blanc » (ils montrent la couleur de la lampe), et les pastilles de couleur.
- Fonctionnalités dans `euryclee/features.py` (discovery, alerts, door_alerts — coupée —, cloud_scenes — coupée —,
  battery_alerts, background).
- Toute fonction passée à `idle_add` / `timeout_add` renvoie False (sauf répétition voulue).

## Architecture

- `backend/catalog.py` (pur) : devices.json de tinytuya → `Device` (id, key, category, node_id = cid, parent, ip,
  version, `dps` = carte des DP). Onglets par CATÉGORIE Tuya (`TABS` : dj lumières, kg interrupteurs, cz prises,
  mcs / wsdcg capteurs, ywbj / sgbj / sos sécurité, wxkg / ykq boutons ; passerelle wfcon cachée), `kind` pour la
  présentation. Lecture d'après les CODES des DP (switch_led, bright_value, cur_power…), jamais leurs numéros.
  Valeurs : `scale` (215, scale 1 = 21,5), batterie (voir plus bas), `battery_state` low/middle/high,
  « switch » d'un capteur d'ouverture = la porte (jamais un interrupteur), fumée « 1 » = alarme. Lumière en mode
  couleur : luminosité = « v » de colour_data_v2 (`brightness`). Vu chez Tof (0.1.0) : mcs faux = fermé ;
  « battery » déclaré 0-500 mais envoyé en POURCENTS (capteur Sonoff : 100 affiché 20 % en 0.1.0) → ramené à 100
  seulement au-delà de 100. Pile toujours lue BRUTE (sans scale) : détecteur de fumée de Tof déclaré en scale 1,
  pile neuve = 100 → affiché 10 % pour toujours (0.2.1).
- `backend/store.py` : copie PRIVÉE du devices.json (~/.config/euryclee, 0600, dossier 0700, écriture sûre),
  `snapshot.json` posé à côté = adresses des Wi-Fi, `addresses.json` (trouvées sur le réseau), `StateCache`
  (~/.cache/euryclee/state.json : dernier état connu — un capteur sur pile ne répond qu'à ses événements).
- `backend/hub.py` : une `Link` (fil) par racine : passerelle + enfants sur UNE connexion persistante (comme
  l'appli), ou appareil Wi-Fi seul. tinytuya n'est touché que par le fil de sa Link. Départ : `subdev_query`
  (en ligne / hors ligne), puis questions d'état envoyées SANS attendre (un capteur endormi bloquait tout :
  20 capteurs = plus d'une minute sans commande possible), réponses par la boucle d'écoute ; commandes en file,
  espacées de 80 ms (`COMMAND_GAP` : « Tout éteindre » en rafale), battement 10 s, relecture des prises à mesure
  toutes les 60 s, reprise après 3 → 60 s. `pushed` = trame STATUS (annonce de l'appareil) ≠ réponse à une
  question : seules les annonces comptent comme appuis de bouton / ouvertures. `Discovery` : annonces UDP 6666 /
  6667 / 7000 (adresse IP et version des Wi-Fi). Erreurs tinytuya (Err 901, 905, 914…) → reconnexion / « badkey ».
- `backend/home.py` (sans GTK, dans la boucle GLib par `post`) : états, en ligne, statut des liens, derniers
  appuis, alertes (fumée, SOS, sirène, ouverture annoncée, pile faible une fois puis réarmée à +10 %). `set` affiche
  tout de suite (l'appareil confirme ensuite), refusé si hors ligne.
- Interface : `ui/window.py` (Adw.ViewStack + ViewSwitcher : étroit sous 1180 sp, barre du bas sous 700 sp ;
  `TabPage` = résumé + « Tout allumer / éteindre » + sections pour Capteurs et Sécurité ; bouton des connexions à
  gauche ; recherche sans accents ; accueil = choisir le devices.json ; glisser-déposer), `ui/tiles.py` (tuile
  FlowBoxChild : clic = détails, interrupteur ou touches d'un interrupteur multiple), `ui/detail.py` (fenêtre par
  appareil : luminosité, blanc, couleur + pastilles, mesures, noms des touches, volume de la sirène, infos, DP
  bruts ; curseurs envoyés 250 ms après le dernier mouvement, jamais bousculés pendant qu'on les tient),
  `ui/notify.py` (repris de Sirène : sans .desktop installé, org.freedesktop.Notifications). ui_smoke n'intercepte
  que `Notifier.send` : l'import de notify.py (`from .. import APP_ID`) plantait chez Tof à la 1re alerte de pile.
- Icônes COULEUR des tuiles, des détails et des connexions (`texts.KIND_ICONS`, `GATEWAY_ICON`,
  data/icons/hicolor/scalable/apps/euryclee-*.svg ; demande de Tof) : jeu « Smart Home Icons » v2 de Darkwing
  (https://ui8.net/darkwing, ressource gratuite UI8 : crédité dans À propos, README, debian/copyright) : ampoule = Icon_electricity, prise =
  Icon_sockets, passerelle = Icon_router ; les autres dessinées dans le même style (même double ombre `sh`,
  dégradés) par un script (interrupteur, capteur d'ouverture, thermomètre, fumée, sirène, bouton, télécommande,
  mouvement, appareil). Éteint / sans nouvelles : `filter: grayscale(1)` + opacité (base.css).
  Tuiles agrandies (demande de Tof) : icône 96 px (`tiles.TILE_ICON`), tuile 196 × 170 au moins (+ marges : 4 par ligne vers 1100 px), détails 120 px.
  Même taille pour TOUTES les tuiles d'un onglet (retour de Tof, capture : capteur de température 315 px de large
  contre 250 pour les portes) : chaque section a sa Gtk.FlowBox, et la tuile du capteur (grand « 23,6 °C ») voulait
  plus de largeur → moins de colonnes → plus large et plus haute. Puis (Tof) : même taille sur TOUS les onglets →
  `MainWindow.tile_sizes` = UN Gtk.SizeGroup(BOTH) pour toutes les tuiles (et tuiles de groupe) de la fenêtre ;
  tuiles d'un onglet reconstruit retirées du groupe (`TabPage.fill`, `build_tabs`). Visible surtout avec un texte
  agrandi (police / mise à l'échelle de Tof) : testé par `tuiles_meme_taille` d'ui_smoke à 96 / 120 / 144 ppp et 13
  largeurs, dans un onglet et d'un onglet à l'autre (échoue sur l'ancien code : 250 / 381, puis 232 × 209 / 234 × 200). Les onglets gardent
  les icônes symboliques (`euryclee-*-symbolic`).
- Scènes par le cloud (`backend/cloud.py`, `ui/scenes.py`) : client OpenAPI Tuya à nous (urllib, signature
  HMAC-SHA256 de 2021 comme tinytuya ; son Cloud.py passe par requests et des URL https en dur : intestable).
  Clés = tinytuya.json du wizard (apiKey, apiSecret, apiRegion ; apiDeviceID souvent VIDE chez Tof → uid lu sur un
  appareil du devices.json, passerelle d'abord), importé avec le devices.json s'il est à
  côté, ou par Préférences → Appareils → API cloud ; copie privée cloud.json (0600). Jeton renouvelé une fois (1010) ;
  TOUTES les maisons de l'uid (vu chez Tof : liste vide avec la première seule ; `Scene.home` pour lancer / activer), diagnostic `trace` (maisons, réponses) affiché sous « Aucune scène » ; scènes /v1.1 puis repli /v1.0. Essai
  « IoT Core » expiré : d'après le MESSAGE de Tuya (« expire ») seulement — vu chez Tof : essai en service jusqu'en
  2027 mais un code 2884xxxx pris pour « expiré » ; ces codes = tout refus d'autorisation → page « Les scènes ne
  sont pas autorisées pour votre projet » (vu chez Tof : « Smart Home Basic Service » ne contient PAS les scènes — sa liste d'API n'a que maisons, pièces, appareils ; doc Tuya : API « Scene Automation » dans le groupe « Smart Home Scene Linkage (Legacy) », scènes et automatisations en /v1.1, trigger / enable / disable en /v1.0 ; à chercher dans Cloud → Cloud Services), réponse brute
  de Tuya (message + code) affichée sous l'explication. Tuya ne donne PAS la
  fin de l'essai par l'API : date notée par Tof (réglage `trial_end`, en ISO ; tapée JJ/MM/AAAA — vu chez Tof : « 25/02/2027 » refusé en silence, rien gardé — gardée dès qu'elle est valide, sans bouton, `scenes.parse_date`), rappelée en tête de l'onglet (orange à 14
  jours, rouge passée). Tout dans un fil, la plus récente lecture gagne. VALIDÉ chez Tof (13 scènes, 17 automatisations) :
  service à souscrire = « [Deprecate]Smart Home Scene Linkage » (Cloud → Cloud Services, Free Trial, puis autorisé
  dans Service API) ; ses scènes étaient dans sa DEUXIÈME maison. Tests : `tests/fake_cloud.py` (vérifie la signature),
  `test_cloud`, étape `scenes_cloud` d'ui_smoke ; `EURYCLEE_CLOUD` = adresse du faux serveur (démo, captures
  `--scenes --tab=scenes [--trial=…]`).
- Mise à jour de la liste des appareils PAR LE CLOUD (demande de Tof : relancer le wizard puis réimporter était
  contraignant) : Préférences → Appareils → « Mettre à jour depuis le cloud » (grisé sans les clés de l'API cloud),
  `cloud.refresh_devices` = ce que fait `tinytuya wizard` (Cloud.getdevices / getmapping de tinytuya 1.21) avec NOTRE
  client signé : uid (`ensure_uid`, comme les scènes), GET /v1.3/iot-03/devices?page_size=75&source_id=uid&
  source_type=tuyaUser par pages (last_row_key ; paramètres TRIÉS, la signature porte dessus), puis
  /v1.1/devices/{id}/specifications → mapping (`build_mapping` = _build_mapping : status puis functions, JSON décodé,
  ℃ → °C) seulement pour un appareil NOUVEAU ou RÉAPPAIRÉ (clé changée), une fois par product_id ; refus (2009) →
  ancien mapping gardé. Entrée = ancienne entrée + champs du cloud (clé, nom, catégorie, node_id, sub…), gateway_id →
  `parent` (sinon la seule passerelle du compte) ; ip et autres champs non redits gardés. Liste vide → erreur, rien
  remplacé. `MainWindow.refresh_from_cloud` (fil) : résumé « 1 nouvel appareil : X · 1 retiré : Y · 1 clé mise à
  jour », fichier privé réécrit, `load()`, toast « Annuler » (ancien fichier remis, `refresh_undo`) ; rien de
  changé → « déjà à jour ». Les réglages d'Euryclée (noms, groupes, touches…) sont par identifiant : gardés. Testé :
  `RefreshDevicesTest` (faux serveur en deux pages, réappairé, retiré, nouveau), `mise_a_jour_cloud` d'ui_smoke.
  VALIDÉ chez Tof sur le vrai cloud (un appareil fraîchement installé est arrivé).
- Réglages enregistrés dans l'appareil (demande de Tof) : groupe « Réglages de l'appareil » des détails
  (`DetailWindow._device_settings`), seulement les DP que le devices.json déclare — voyant `light_mode` (none / relay /
  pos = toujours éteint / suit la lumière / repère dans le noir ; explication en description du groupe : en
  sous-titre de la ligne, la valeur était tronquée), voyant booléen (switch_backlight, Indicatorlight…), état après
  une coupure (`relay_status`), verrouillage enfant ; valeur inconnue montrée telle quelle. Projet cloud passé en
  « DP Instruction » (Tof) : le wizard relancé déclare davantage de DP (countdown_N, light_mode…).
- Groupes de lumières (demande de Tof ; LOCAUX, choix de Tof) : les groupes de Smart Life sont dans le cloud de
  Tuya, ni dans le devices.json du wizard ni dans le protocole local — on ne les lit pas. `backend/groups.py`
  (réglage `groups` : [{id, name, members}], membre = « id » ou « id:dp » pour UNE touche d'un interrupteur
  multiple ; `load` ignore les entrées abîmées), `Home.group_members` / `group_state` / `set_group_power` /
  `set_group_brightness` (lampes réglables à la valeur, autres membres seulement allumés ; `Home.set_brightness`
  partagé avec control.py : mode couleur = « v » de la couleur), chaque membre commandé en local comme depuis sa
  tuile. `ui/groups.py` : ONGLET « Groupes » (après Prises, toujours présent : on y crée le premier — page « Aucun
  groupe » + bouton ; retour de Tof : en tête de Lumières, un groupe de prises ou d'interrupteurs y était mal rangé),
  `GroupTile` (interrupteur allumé si un membre l'est ; icône d'après les membres, `groups.group_icon` — demande de
  Tof : trois ampoules / interrupteurs / prises si tous de la même sorte, sinon le mélange interrupteur + prise +
  ampoule ; fabriquées par `tools/group_icons.py` à partir des icônes des appareils, chaque objet avec son ombre ;
  textes « lumières » pour un groupe de lampes, « appareils » sinon ; onglet : `euryclee-group-symbolic`, deux
  cartes empilées), « Nouveau groupe… » de l'en-tête (`GroupEditor` : nom + cases, interrupteurs touche par touche), `GroupWindow`
  (tout allumer, luminosité, chaque membre, crayon = modifier, Supprimer avec « Annuler »). Mentor : Describe les
  donne comme appareils `group:<id>` (kind « group », tab « lights » GARDÉ pour Mentor, qui ne lit que lights /
  switches / plugs) ; SetPower / SetBrightness les prennent par
  identifiant ou nom (un appareil du même nom passe avant). Raison : Tof avait deux scènes Smart Life par ensemble
  de lampes (« Séjour » ON, « ambiance » OFF) pour ses routines Alexa ; « Mentor, allume / éteins le séjour » passe
  maintenant par le groupe. Testé : `GroupTest`, `groupes` d'ui_smoke ; capture `--group [--group-detail]`.
- Touches inutilisées (retour de Tof : interrupteurs Aqara à UN bouton déclarés avec deux touches ; « allume » de
  Mentor actionnait les deux, ses télérupteurs changeaient deux fois d'état) : réglage `unused_outlets` ({id: [DP]}),
  détails → « Touches utilisées » (la dernière ne se coupe pas). `catalog.UNUSED_OUTLETS` (posé par la fenêtre,
  `set_unused_outlets`) filtre `Device.power_dps()` À LA SOURCE : tuile, groupes, « Tout allumer », Describe et
  SetPower de Mentor ; `all_power_dps()` = toutes les touches déclarées. Noms des touches rangés d'après TOUTES les
  touches (`texts.outlet_name(…, full=)`). Testé : `UnusedOutletTest`, `touche_inutilisee` d'ui_smoke.
- Touches derrière un TÉLÉRUPTEUR (retour de Tof : l'interrupteur n'envoie qu'une impulsion, seul « allumer » la
  produit — ses routines Alexa « allume » ET « éteins » envoyaient « allumer ») : réglage `impulse_outlets` ({id: [DP]}),
  détails → « Derrière un télérupteur » (interrupteurs seulement). `catalog.IMPULSE_OUTLETS` / `Device.is_impulse` /
  `toggle_dps` ; `Home.set_power` envoie TOUJOURS True pour ces touches (tuile, groupes, Mentor : « télérupteur
  actionné ») ; exclues de « Tout allumer / éteindre » (`set_tab_power`, comme Smart Life) ; pas d'état (la touche ne
  dit rien de la lampe) : tuile = bouton ⇄ (`tiles.pulse_button`), état « Télérupteur », détails = « Basculer ».
  Limite assumée : « éteins » sur une lampe déjà éteinte l'allume. Testé : `ImpulseOutletTest`, `touche_inutilisee`
  d'ui_smoke ; capture `--impulse` (`--detail=` accepte aussi un identifiant).
- Tuiles masquées (retour de Tof : « Masquer la tuile ne fonctionne pas » — sans doute « Afficher les tuiles
  masquées » activé, rien ne le disait) : une tuile masquée montrée est estompée (`.eu-hidden`) avec l'icône
  view-conceal et une infobulle ; dans les détails, la ligne « Masquer la tuile » le rappelle en sous-titre.
- Télécommandes de lampes (« Télécommande 2 » de Tof : switch_controller booléen, bright_controller / temp_controller
  nombres, mode_controller) : comptées comme appuis (`catalog.CONTROLLER_CODES`), textes « Allumer », « Luminosité
  50 % », « Mode Couleur » (`texts.event_text(valeur, code, dp)`).
- Scènes et automatisations liées à un appareil (demande de Tof ; onglet Scènes activé) : groupe des détails
  (`DetailWindow._cloud_group`, tenu à jour par `ScenesPage.listeners`) — automatisations dont une CONDITION ou une
  ACTION cite l'appareil (interrupteur pour les activer / couper), scènes dont une action le cite (« Lancer »).
  Formes de la vraie API vues chez Tof par `tools/automations.py` (diagnostic, n'affiche aucune clé) : condition
  entity_type 1 = {entity_id, display: {code, operator, value}}, 13 = expr [["$dp101", "==", true]…] (`dp:101`),
  6 / 16 / 3 = heure / soleil / météo (ignorées) ; action dpIssue = {entity_id, executor_property: {code: valeur}},
  toggle = {switch_1: "toggle"} (« Inverser ») ; ignorées : deviceGroupDpIssue (id de GROUPE), standardBatchControl
  (vide), ruleTrigger / ruleEnable (scène), delay, appPushTrigger
  (`cloud.parse_conditions` / `parse_actions` / `linked`). Texte en clair : `texts.cloud_link_text` (« Touche 1 ·
  Appui simple », « Ouverte », « Température > 26,0 °C », « Luminosité 50 % »). Boutons de scène associés depuis leur
  fiche Smart Life (SAM Double de Tof) : PAS dans les automatisations, aucune API connue — rien à montrer.
- Aspirateur Xiaomi : PARTI dans Éole (ToFpon/eole, demande de Tof, décembre 2026 ; ~/eole). Jusqu'à Euryclée 0.10,
  onglet « Aspirateur » (miIO local, carte par le compte Xiaomi, éditeur) : tout le code, ses notes et ses tests sont
  dans Éole. Ici il ne reste que : `store.forget_devices` ne touche plus à xiaomi.json / xiaomi-cloud.json (Éole les
  COPIE à son premier lancement avec les cartes de ~/.local/share/euryclee/maps), et Vacuum / VacuumRooms du D-Bus,
  gardées pour un ancien Mentor, qui répondent (False, « L'aspirateur est maintenant dans Éole ») ; Describe rend
  `vacuums: []`. Mentor parle maintenant à Éole (io.github.eole.Eole, mêmes méthodes).
- Arrière-plan et commandes pour Mentor (étape 1 de l'assistant vocal de Tof ; Mentor = appli à part, dépôt
  ToFpon/mentor) : fonctionnalité `background` (active par défaut) — icône de la barre (`euryclee/tray.py`, copie de
  celle de Sirène + `bar_present`), menu : état (`MainWindow.summary_text` : alerte, sinon lumières allumées),
  « Éteindre toutes les lumières », « Afficher Euryclée », « Quitter » ; fermer la fenêtre la CACHE (`app.window_closing`,
  seulement s'il y a une barre AppIndicator ; `hold()`) : la fenêtre porte Home et les alertes, elle
  n'est jamais détruite en arrière-plan (moins risqué que de sortir le moteur de la fenêtre). `--background`
  (HANDLES_COMMAND_LINE) : fenêtre créée cachée (`ensure_window`). Ctrl+Q / « Quitter » : `_quitting`. Lancement à
  l'ouverture de session : `euryclee/autostart.py` (copie de Sirène), Préférences → Général → Démarrage, PAS coché
  d'office. Commandes D-Bus (`euryclee/control.py`, objet `/io/github/euryclee/Euryclee/Control`, interface
  `io.github.euryclee.Control`, sur le nom de l'application) : Describe (JSON), SetPower, SetOutlet, SetBrightness,
  TabPower, RunScene (réponse au retour du
  cloud), ShowWindow ; appareils / scènes par identifiant OU nom (`folded` : casse, accents, espaces).
  Raison d'être : beaucoup d'appareils Tuya en Wi-Fi n'acceptent qu'UNE connexion locale — Euryclée seule les tient.
  Describe : `impulse` (toutes les touches derrière un télérupteur) et `impulse_outlets` (indices, interrupteur
  multiple) → Mentor dit « J'ai actionné le télérupteur de la cuisine ».
  Réponse de SetOutlet / SetPower sur UNE touche : le nom de la touche (vu chez Tof : « allume la cuisine » →
  « « Inter E/C » allumé », le nom de l'interrupteur double) → `texts.outlet_name`.
  Testé : `commandes_mentor` (vrais appels D-Bus sous dbus-run-session), `arriere_plan` d'ui_smoke.
- PIÈGES vus ici : Adw.PreferencesGroup range ses LIGNES avant tout autre widget (boutons Blanc / Couleur =
  `set_header_suffix`) et ne met dans sa liste que des `Adw.PreferencesRow` (un Gtk.ListBoxRow sortait du cadre) ;
  une bulle Gtk.Box dont l'image est hexpand s'étire → `set_hexpand(False)` sur la bulle.

## Chasse de décembre 2026 (tests `HuntTest` et `audit_decembre` d'ui_smoke, ils échouent sur la 1.0.0)

- ALERTES : « avant » = valeurs reçues depuis la connexion (`Home._heard`), jamais le cache. Fin d'alerte manquée (PC
  éteint), le cache disait encore « fumée » : la vraie alerte suivante n'était PAS signalée (idem sirène, porte).
- Fin de session (SIGTERM) : `do_shutdown` arrête la maison et enregistre le cache ; la dernière valeur (« porte
  fermée ») était perdue.
- Adresse tapée ou trouvée après l'import : gagne sur celle du devices.json (elle était oubliée au démarrage suivant).
- Liste relue (cloud, import) : fenêtres de détails ouvertes fermées (elles parlaient à l'ancienne maison).
- Noms en texte brut dans les groupes, touches et Préférences (« Tom & Léa ») ; modifier un groupe garde ses membres
  masqués ; lampe sans points de données : sa fenêtre s'ouvre.
- `autostart.enabled()` lit « Hidden=true » (coupé par Éos ou GNOME) ; repris de Sirène.

## Tests

```sh
python3.12 -m unittest discover -s tests            # moteur : vrai tinytuya contre de faux appareils
xvfb-run -a python3.12 tests/ui_smoke.py             # doit finir par « Aucune erreur. »
dbus-run-session -- xvfb-run -a python3.12 tests/ui_smoke.py   # + vrais appels D-Bus (commandes de Mentor)
LANGUAGE=en … ; LANGUAGE=de …
python3 -m pyflakes euryclee/*.py euryclee/backend euryclee/ui tests tools
```

`tests/fake_tuya.py` : faux appareils Tuya qui parlent le VRAI protocole — passerelle 3.5 (négociation de la clé de
session, GCM), Wi-Fi 3.3 (ECB), enfants par cid, enfants endormis / hors ligne, `push` (événement), `drop_clients`
(coupure), annonce UDP. `tests/sample.py` : installation calquée sur celle de Tof (fausses clés). `tests/demo.py` :
session jetable avec passerelle sur 127.0.0.1 et prise Wi-Fi sur 127.0.0.2 (même port : `EURYCLEE_PORT`).
Captures : `LANGUAGE=fr xvfb-run -a -s "-screen 0 1400x1000x24" python3.12 tools/screenshot.py SORTIE.png [--dark]
[--size=LxH] [--tab=…] [--detail=NOM] [--welcome] [--search=TEXTE] [--prefs=…] [--links]`.
Pas de vrais appareils ici : les essais réels sont faits par Tof.

## Publication (comme Éos)

Paquet, commande et module : `euryclee` (nom libre chez Debian, absent d'Ubuntu noble ; vérifié le 29/11/2026).
PPA `ppa:nourpon/euryclee` (créé par Tof) : `tools/ppa.sh` chez Tof (noble puis resolute, garde-fou « à » en fin de
ligne du changelog, puis le site par `tools/site.sh`, dossier Euryclee des pages perso Free). Nouvelle version :
version dans `euryclee/__init__.py`, `debian/euryclee.1`, `<release>` de la fiche AppStream, entrée de
`debian/changelog` (« X~noble1 », date RÉELLE — `date -R`), commit « Version X » sur main :
`.github/workflows/release-deb.yml` publie le .deb (seulement pour un commit « Version… »). Depends :
python3-cryptography (tinytuya embarqué : licence Expat dans debian/copyright). Site : `site/index.html` (anglais,
tons « foyer » brun et ambre ; Odysseus bleu, Ithaca violet, Nausicaa orange, Calypso turquoise, Télémaque vert,
Sirène corail, Argos doré, Éos aurore, Phémios bronze) ; version dans la pastille et l'accroche ; aucune ligne de
plus de 512 caractères. Captures : `site/img/` en anglais, sombre sauf light.png (dark, light = `--tab=switches`,
sensors, security, plugs, detail = `--detail="TV strip"`, welcome) ; README `docs/captures/` en français
(lumieres, capteurs, details = `--detail="Bandeau TV"`, accueil). Paquet vérifié ici : dpkg-buildpackage,
lintian sans remarque, appstreamcli validate (note pédante), installé puis lancé (python3.12).

## Feuille de route

1. FAIT et publié en 0.1.0, 0.1.1, 0.2.0 (onglet Scènes par le cloud), 0.2.1 (réglages de l'appareil, tuiles masquées signalées, télécommandes de lampes), 0.2.2 (scènes et automatisations liées dans les détails, pile sans scale), 0.3.0 (aspirateur Xiaomi X20+ en local, validé chez Tof), 0.4.0 (carte par le compte Xiaomi, nettoyage par pièce et par zone, validés chez Tof), puis 0.4.1 (réglages par pièce dans les deux sens, zoom et déplacement de la carte, validés chez Tof) (icônes couleur, tuiles agrandies, piles, notifications) : import du devices.json, connexions locales, six onglets, tuiles, détails,
   alertes, préférences, traductions.
2. Ensuite : paquet / PPA / site (sur « on publie »).
   FAIT et publié en 0.5.0 (validé par Tof, avec Mentor 0.1.0) : arrière-plan + icône + commandes D-Bus pour
   Mentor, l'assistant vocal (appli à part, ToFpon/mentor).
   FAIT et publié en 0.6.0 (validé par Tof) : groupes de lumières locaux (compris par Mentor), tuile d'un capteur
   de température en « °C » avec l'humidité dessous (`Tile.big_sub`), la batterie seule sur la ligne d'état.
   FAIT et publié en 0.6.1 (validé par Tof : « parfait ») : onglet Groupes, icône d'un groupe d'après ses membres.
   FAIT et publié en 0.6.2 (validé par Tof : « nickel ») : toutes les tuiles à la même taille, sur tous les onglets.
   FAIT et publié en 0.7.0 (validé par Tof : « parfait ») : touches inutilisées (Aqara à un bouton), touches derrière
   un télérupteur.
   FAIT et publié en 0.8.0 (validé par Tof : « super bien ») : mise à jour de la liste des appareils depuis le cloud.
   FAIT et publié en 0.8.1 (validé par Tof, avec Mentor 0.5.0) : valeurs des capteurs dans Describe (questions).
   FAIT et publié en 0.8.2 (validé par Tof) : réponse à Mentor avec le nom de la touche commandée.
   FAIT et publié en 0.8.3 (validé par Tof, avec Mentor 0.6.0) : touches derrière un télérupteur dans Describe.
   FAIT et publié en 0.8.4 (validé par Tof) : arrêter les actions de la station de l'aspirateur.
   FAIT et publié en 0.9.0 (validé par Tof : « nickel ») : position du robot et tracé du nettoyage en direct sur la carte.
   FAIT et publié en 0.10.0 (validé par Tof : « ça marche du feu de dieu ») : modifier la carte (renommer, fusionner,
   diviser), murs virtuels et zones interdites, volume de la voix.
   FAIT et publié en 1.0.0 (avec Éole 1.0.0 ; 1.0.0 choix de Tof : mûre, essayée dans plein de cas) : l'aspirateur quitte Euryclée pour Éole.
   Idée de départ (Tof, par curiosité) : assistant vocal pour piloter la maison depuis le PC.
   Pistes : reconnaissance locale (Vosk ou whisper.cpp, PAS dans apt : moteur embarqué + modèle 50 Mo à 1,5 Go,
   comme yt-dlp dans Phémios ; PocketSphinx d'apt comprend mal le français), réponse espeak-ng (apt) ou Piper,
   commandes simples (« allume le salon », « lance l'aspirateur dans la cuisine ») vers les appareils d'Euryclée.
   ABANDONNÉ (choix de Tof) : les seuils de charge du portable dans Euryclée — son service « Lola » (systemd
   utilisateur + tinytuya 1.17.6 installé par pip, à ne pas toucher) reste tel quel : Euryclée n'est pas ouverte en
   permanence. Piles : pourcentages gardés (choix de Tof ; Smart Life ne montre qu'une icône pleine / vide).
