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
- Aspirateur robot Xiaomi EN LOCAL (demande de Tof : son X20+, `xiaomi.vacuum.c102gl`, idée venue de
  sergey-brutsky/mi-home, en C# : rien repris, protocole réécrit) : `backend/miio.py` = protocole miIO (UDP 54321,
  hello 0x2131 + 0xFF, AES-128-CBC clé MD5(token) / IV MD5(clé + token), somme MD5 ; MIoT get_properties par
  15 au plus, set_properties, action ; token faux = SILENCE, pas d'erreur → « Injoignable »). `backend/vacuum.py` :
  spécification MIoT du X20+ (miot-spec.org, lue le 01/12/2026 : statut 2.1, défaut 2.2, aspiration 2.3, pile 3.1,
  durée 4.2, serpillière 4.5, verrouillage 4.27, brosses 9.2 / 10.2, filtre 11.1, mop 18.1, totaux 12.2 / 12.3 ;
  actions nettoyer 2.1 (reprend aussi), pause 2.2 (stop-sweeping = PAUSE, vu chez Tof), base 3.1, localiser 7.1, vider 2.4, laver 2.6, sécher 2.8).
  Station (demande de Tof) : le bouton « Lancer » devient « Arrêter » pendant l'action (`X20["station"]`,
  `station_button` / `station_action`, d'après le statut) — séchage (8) → stop-dry 2.9, seul arrêt propre de la
  spécification ; lavage (9 / 10) et vidage (22) → stop-sweeping 2.2 (lavage : pause, statut 21 « WashingMopPause »,
  bouton « Reprendre » = laver 2.6). Séchage VALIDÉ chez Tof ;
  lavage / vidage pas encore essayés (Xiaomi Home a un bouton « Arrêter le lavage de la serpillière »).
  Fichier `xiaomi.json` privé (0600, token = SECRET ; effacé par « Oublier les appareils »), `VacuumLink` (fil : relecture 5 s en
  nettoyage, 20 s sinon, commandes une à une). `ui/vacuum.py` : onglet « Aspirateur » (après les onglets Tuya, avant
  Scènes ; liens gardés entre deux reconstructions des onglets, `MainWindow._sync_vacuums`), Préférences →
  Appareils → « Aspirateurs Xiaomi » (Ajouter… : sortie de « Xiaomi Cloud Tokens Extractor » collée, champs vérifiés ;
  Retirer). Carte et pièces : voir plus bas. Tests : `tests/fake_miio.py` (vrai
  protocole, faux token), `test_vacuum`, étape `aspirateur` d'ui_smoke ; capture `--vacuum` ; `EURYCLEE_MIIO_PORT`.
  Pas d'aspirateur ici ; VALIDÉ chez Tof sur son vrai X20+ (0.3.0).
- CARTE de l'aspirateur et nettoyage par pièce (demande de Tof, « le beurre et l'argent du beurre » ; X20+ = un
  Dreame) : en local, `map-req` (6.1) renvoie des champs VIDES (vu chez Tof, `tools/vacuum_map.py`) — la carte passe
  par le cloud de XIAOMI, deuxième exception au « tout en local », seulement à la demande (bouton « Actualiser » /
  « Se connecter… »). Repris de dreame-vacuum (Tasshack, MIT : crédité À propos, README, debian/copyright), réécrit
  sans requests / pycryptodome : `backend/xiaomi_cloud.py` (connexion account.xiaomi.com en 3 étapes, code de
  vérification par SMS / courriel, captcha ; appels https://de.api.io.mi.com/app chiffrés en RC4 maison ; session
  gardée dans xiaomi-cloud.json 0600, JAMAIS le mot de passe), `backend/vacuum_maps.py` (l'aspirateur dépose sa carte
  sur demande locale, nom du fichier = propriété 6.3 lue au cloud, get_interim_file_url, téléchargement ; CHAQUE carte
  sauvegardée dans ~/.local/share/euryclee/maps/carte-*.json, 0600 ; la dernière est relue au démarrage : le nettoyage
  par pièce marche sans le cloud), `backend/dreame_map.py` (base64 « _ - », AES-256-CBC clé = sha256(clé du nom du
  fichier)[:32], IV = clé du MODÈLE tirée de la table DEVICE_INFO de dreame-vacuum, zlib ; en-tête 27 octets, cases,
  JSON). PIÈGE vu sur la vraie carte de Tof : robot sur sa base, image du moment TOUTE à 0 ; la carte enregistrée
  est dans « rism » (base64 + zlib, sans chiffrement) avec « seg_inf » (noms en base64 : C, WC, Ch1, Entrée, SDB…) ;
  réglages par pièce de l'appli dans « cleanset » ({id: [aspiration, eau, passages, ordre, mode, ?]}) — décodé
  grâce à une capture de Xiaomi Home chez Tof (pièce C = [2, 4, 2, 1, 2, 0] : Fort, eau « Niveau 3 », 2 passages,
  1re, « Aspiration et lavage ») : aspiration 0-3 = Silencieux / Standard / Fort / Turbo, eau 2-4 = Niveau 1-3 (à
  confirmer), mode 2 = aspiration et lavage ; X20+ : 2 PASSAGES AU PLUS (Xiaomi Home n'en propose pas 3).
  Réglages par pièce dans les DEUX SENS (demande de Tof) : dépliée, chaque pièce montre mode (Aspiration / Lavage /
  Aspiration et lavage), aspiration, « Sortie d'eau pour le lavage » Niveau 1-3 (cachée en aspiration seule),
  passages 1-2 ; un changement est ENREGISTRÉ dans l'aspirateur 1 s après le dernier (`MapSection._setting`), action
  locale 6.2 « update-map » + {"customeClean": [[pièce, aspiration, eau, passages, mode, …]]} — la forme envoyée n'a
  PAS l'ordre (dreame-vacuum MapEditor.cleanset), valeurs inconnues gardées (`dreame_map.room_settings` /
  `set_room_setting` / `cleanset_params`). Avec « customeClean » actif, le robot suit SES réglages même si le
  nettoyage par pièce en envoie d'autres : c'est pour ça qu'on les enregistre. La carte sauvegardée garde les anciens
  jusqu'à la prochaine actualisation (↻). Cases v1 : id de
  pièce = p & 0x3F, mur = p >> 7 ; retournées verticalement pour l'image (sens VALIDÉ chez Tof). Nettoyage par
  pièce LOCAL : action 4.1, [{piid 1: 18}, {piid 10: {"selects": [[pièce, passages, aspiration, eau, ordre]]}}].
  `ui/vacuum_map.py` : `MapView` (cairo, clic = pièce choisie), `MapSection` (pièces dans l'ordre de l'appli,
  aspiration / passages par pièce pour ce lancement, « Nettoyer N pièces », sauvegardes, déconnexion ; VALIDÉ chez
  Tof : le WC lancé comme depuis Xiaomi Home ; pièces lancées DÉCOCHÉES toutes seules quand le robot a nettoyé
  (statut 1 / 7 / 12) puis est revenu (2 / 6 / 8 / 13), `state_changed` ; choisies = couleur saturée et assombrie
  (`dreame_map.vivid`), les autres presque effacées (`faded`) — demande de Tof, l'écart doit sauter aux yeux),
  `LoginDialog`. ZONES (demande de Tof) : bouton Pièces / Zones au-dessus de la carte ; en mode Zones, glisser =
  rectangle (`MapView._drag_*`, 30 cm au moins : `dreame_map.MIN_ZONE_MM`, 10 au plus), liste « Zone N · l × h m » avec
  corbeille, aspiration et passages communs, eau = la valeur la plus courante du cleanset ; action 4.1 statut 19 +
  {"areas": [[x1, y1, x2, y2 en mm, passages, aspiration, eau]]} (`zone_clean_params`, `image_to_mm` = inverse de
  `to_image`) ; zones effacées toutes seules à la fin comme les pièces ; zones oubliées si la carte change de cadre.
  VALIDÉ chez Tof (« plus précis qu'avec les doigts »). Réglages par pièce dans les deux sens VALIDÉS chez Tof (pris en compte par
  Xiaomi Home). ZOOM (demande de Tof) : molette sur la carte = zoom autour du pointeur (×1 à ×8, contrôleur en
  CAPTURE : la page ne défile pas), glisser = déplacer (bouton gauche en mode Pièces, milieu / droit dans les deux
  modes ; un glisser n'est pas un clic sur une pièce : `_moved`), boutons +, −, carte entière en surimpression ;
  `MapView.zoom` / `pan`, `_layout(raw=)`, `zoom_at`, `reset_view` ; capture `--mapzoom=2`. Capture `--vacuum --map --zones`. Outil `tools/xiaomi_map.py` (même chaîne en ligne de commande, validée chez Tof).
  SUIVI EN DIRECT (demande de Tof, comme Xiaomi Home) : position du robot (en-tête ; 32767 = inconnue, `has_robot`)
  et TRACÉ du nettoyage (champ « tr » de la carte du moment, format de dreame-vacuum : lettre de mode S aspiration /
  W aspiration + lavage / M lavage = début d'un morceau en mm absolus, « L » = déplacement relatif, « l » = suite en
  absolu ; `dreame_map.parse_path`, repris par `decode` quand la carte enregistrée « rism » est rendue). Dessin
  (`MapView._draw_path`) : trait FIN ROUGE seul (`PATH_RGB`, chemin du centre du robot ; la bande blanche de la largeur
  du robot, essayée d'abord, brouillait la carte : Tof a préféré le trait seul), points décalés d'une demi-case comme
  dreame-vacuum (`MapView._point`, zones inchangées), robot orienté. Zones tracées en vert fluo (`ZONE_RGB`, liseré
  sombre ; demande de Tof). Pendant que le robot bouge (statuts `LIVE` 1 / 5 / 7 / 10 / 11 / 12 / 23) et
  carte affichée : carte du moment redemandée toutes les 8 s (`MapSection._sync_live` / `_live_tick`, fetch avec
  `save=False` : aucune sauvegarde, `wait` 2 s) → `set_live` (zoom, sélection, image gardés ; carte agrandie par le
  robot → reprise entière si pas de zones tracées) ; une dernière fois à l'arrêt ; arrêté avec la page. Erreurs
  muettes (réessai au tour suivant). PIÈGE vu chez Tof (sauvegarde prise pendant un nettoyage) : tracé décalé d'un
  demi-mètre vers le bas, pièces aux formes différentes de Xiaomi Home — la carte « rism » datait d'un ANCIEN relevé ;
  pendant un nettoyage la carte du moment a ses pièces À JOUR (« fsm » = 1, codage de dreame-vacuum frame_map : pièce =
  pixel >> 2, 63 mur, 62 / 61 sol ; sinon pixel & 0x3F, 2 mur, 1 / 3 sol) → c'est ELLE qui est rendue, noms et types
  repris de « rism » (mêmes numéros) ; « rism » seulement quand la carte du moment est vide (robot sur sa base). Testé :
  `test_frame_map_while_cleaning`. Capture `--vacuum --map --live` (`demo_map.live_trace`).
  MODIFIER LA CARTE (demande de Tof, « Éditeur de zone » et « Mur virtuel & zone d'accès restreint » de Xiaomi Home) :
  modes « Modifier » et « Interdits » à côté de Pièces / Zones ; tout passe par l'action LOCALE 6.2 (paramètre 4, comme
  les réglages par pièce), formes de dreame-vacuum (device.py) — `dreame_map.rename_params` {"nsr": {pièce: {name
  base64, type 0, index 0, roomID}}, "mapid"}, `merge_params` {"msr": [a, b], "mapid"}, `split_params` {"dsrid":
  [x1, y1, x2, y2, pièce], "mapid"} (mm), `restricted_params` {"vw": {"line", "rect", "mop"}} (remplace TOUT
  l'ensemble ; valeurs en plus d'une zone gardées). « mapid » = numéro de la carte ENREGISTRÉE (`MapData.saved_id`,
  celui de « rism » ; carte du moment pendant un nettoyage : celui de rism quand même). Voisines (« nei_id ») =
  choix de « Fusionner avec » (inconnues : toutes les autres). Mode Modifier : clic = pièce, glisser = ligne de
  division (orange, pièce traversée choisie : `room_crossed`) ; confirmations avant fusion / division ; rien pendant
  que le robot bouge (`_busy_robot`). Mode Interdits : Mur / Zone interdite / Sans lavage puis glisser (murs rouges,
  zones rouges ou violettes, montrés dans TOUS les modes, lus dans « vw » de la carte), liste avec corbeille,
  « Enregistrer dans l'aspirateur » / « Annuler les changements » (`restrict_dirty`), 20 au plus. Accepté →
  `MapSection.edited` (nom changé tout de suite, carte redemandée 5 s après). Volume de la voix (7.1) : curseur des
  Réglages, envoyé 400 ms après le dernier mouvement. PAS ESSAYÉ sur un vrai X20+ ici : essais chez Tof (sauvegarde
  de la carte dans Xiaomi Home avant). Testé : `test_map_edits`, fin d'`aspirateur` d'ui_smoke ; captures
  `--vacuum --map --edit` / `--restrict`.
  Tests : `test_dreame_map` (carte fabriquée au même format, RC4 contre un vecteur connu), étape `aspirateur` d'ui_smoke
  (faux compte avec code), `tests/demo_map.py` (faux appartement, capture `--vacuum --map --rooms=1,3`).
- Arrière-plan et commandes pour Mentor (étape 1 de l'assistant vocal de Tof ; Mentor = appli à part, dépôt
  ToFpon/mentor) : fonctionnalité `background` (active par défaut) — icône de la barre (`euryclee/tray.py`, copie de
  celle de Sirène + `bar_present`), menu : état (`MainWindow.summary_text` : alerte, sinon lumières allumées),
  « Éteindre toutes les lumières », « Afficher Euryclée », « Quitter » ; fermer la fenêtre la CACHE (`app.window_closing`,
  seulement s'il y a une barre AppIndicator ; `hold()`) : la fenêtre porte Home, l'aspirateur et les alertes, elle
  n'est jamais détruite en arrière-plan (moins risqué que de sortir le moteur de la fenêtre). `--background`
  (HANDLES_COMMAND_LINE) : fenêtre créée cachée (`ensure_window`). Ctrl+Q / « Quitter » : `_quitting`. Lancement à
  l'ouverture de session : `euryclee/autostart.py` (copie de Sirène), Préférences → Général → Démarrage, PAS coché
  d'office. Commandes D-Bus (`euryclee/control.py`, objet `/io/github/euryclee/Euryclee/Control`, interface
  `io.github.euryclee.Control`, sur le nom de l'application) : Describe (JSON), SetPower, SetOutlet, SetBrightness,
  TabPower, Vacuum (start / stop / dock / locate), VacuumRooms (noms de la carte), RunScene (réponse au retour du
  cloud), ShowWindow ; appareils / pièces / scènes par identifiant OU nom (`folded` : casse, accents, espaces).
  Raison d'être : beaucoup d'appareils Tuya en Wi-Fi n'acceptent qu'UNE connexion locale — Euryclée seule les tient.
  Describe : `impulse` (toutes les touches derrière un télérupteur) et `impulse_outlets` (indices, interrupteur
  multiple) → Mentor dit « J'ai actionné le télérupteur de la cuisine ».
  Réponse de SetOutlet / SetPower sur UNE touche : le nom de la touche (vu chez Tof : « allume la cuisine » →
  « « Inter E/C » allumé », le nom de l'interrupteur double) → `texts.outlet_name`.
  Testé : `commandes_mentor` (vrais appels D-Bus sous dbus-run-session), `arriere_plan`, fin d'`aspirateur` d'ui_smoke.
- PIÈGES vus ici : Adw.PreferencesGroup range ses LIGNES avant tout autre widget (boutons Blanc / Couleur =
  `set_header_suffix`) et ne met dans sa liste que des `Adw.PreferencesRow` (un Gtk.ListBoxRow sortait du cadre) ;
  une bulle Gtk.Box dont l'image est hexpand s'étire → `set_hexpand(False)` sur la bulle.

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
   Idée de départ (Tof, par curiosité) : assistant vocal pour piloter la maison depuis le PC.
   Pistes : reconnaissance locale (Vosk ou whisper.cpp, PAS dans apt : moteur embarqué + modèle 50 Mo à 1,5 Go,
   comme yt-dlp dans Phémios ; PocketSphinx d'apt comprend mal le français), réponse espeak-ng (apt) ou Piper,
   commandes simples (« allume le salon », « lance l'aspirateur dans la cuisine ») vers les appareils d'Euryclée.
   ABANDONNÉ (choix de Tof) : les seuils de charge du portable dans Euryclée — son service « Lola » (systemd
   utilisateur + tinytuya 1.17.6 installé par pip, à ne pas toucher) reste tel quel : Euryclée n'est pas ouverte en
   permanence. Piles : pourcentages gardés (choix de Tof ; Smart Life ne montre qu'une icône pleine / vide).
