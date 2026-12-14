# RoomKit en mode assistant

## Essayer la conversation dans l’application

Depuis la racine du projet, lancer `uv run --no-sync python -m roomkit_assistant`. Appuyer sur **F11** ou cliquer sur l’icône plein écran, puis démarrer **Live** avec le bouton central.

Demander « Quel est le meilleur moment pour voir les étoiles ? ». La question apparaît, puis la réponse se déroule au rythme de **Chat**. Interrompre l’assistant avec « Et si je reste en ville ? ». Après la réponse, l’horloge reprend sa place au bout de cinq secondes si aucune carte n’est affichée. Live reste ouvert.

Pendant une tâche, la réponse passe au-dessus des cartes. Toucher l’horloge pour masquer les paroles, les aperçus et les raccourcis. Toucher à nouveau pour les retrouver.

Ces deux captures de l’application utilisent une conversation et des tâches simulées. [Réponse en plein écran](conversation-native.png) · [Réponse avec les cartes](conversation-cartes.png)

## Essayer la carte Musique

Lancer une chanson, puis demander « Affiche la carte musique » dans Live. Sur Mac, autoriser l’accès à Spotify ou à Musique si macOS le propose. Changer de morceau dans le lecteur, puis terminer Live. La carte reste disponible, avec les commandes de lecture. La croix la masque et laisse la musique jouer.

[Carte seule](musique-native.png) · [Carte avec les tâches et la conversation](musique-cartes.png). Ces captures de l’application utilisent des données de lecture simulées.

## Essayer les minuteurs

Demander « Lance un minuteur de cinq minutes pour le thé », puis « Ajoute un minuteur de deux minutes pour les œufs ». Balayer les cartes pour passer de l'un à l'autre. Essayer **Pause**, puis « Reprends le minuteur du thé ». Les minuteurs continuent après la fin de Live tant que RoomKit reste ouvert.

[Minuteur seul](minuteur-natif.png) · [Minuteur, musique et tâche](minuteur-cartes.png). Les captures utilisent des exemples de données dans l’application native.

## Essayer la météo

Avec `roomkit-tools` et `roomkit-assistant` côte à côte, lancer `uv run --no-sync --with ../roomkit-tools python -m roomkit_assistant` depuis le dossier de l’assistant. Dans **Settings → Integrations → Tools → Weather**, choisir **Open-Meteo** sans clé ou **OpenWeatherMap** avec une clé. Saisir une ville par défaut permet de demander « Quel temps fait-il ? » sans la nommer.

## Essayer les nouvelles cartes

[Aperçu des dix cartes de résultats](cartes-apercu.png) · [Météo entre les courses et l’agenda](meteo-cartes.png). Ces captures montrent les composants Qt de l’application avec des exemples fictifs.

Relancer RoomKit, passer en plein écran avec **F11**, puis démarrer **Live**. Vérifier que **Settings → Integrations → Tools → Conversation → Assistant cards** est activé. Le modèle choisit d’afficher la carte. S’il donne uniquement une réponse orale, lui demander « Affiche la carte correspondante ».

| Demande à essayer | Ce que tu peux vérifier |
| --- | --- |
| « Fais-moi une liste de courses avec des fraises, du basilic, du pain et de l’huile. » | Cocher le pain, puis passer à la deuxième page avec la flèche du haut. Un balayage sur un article ne doit pas le cocher. |
| « Donne-moi la recette d’une limonade, étape par étape. » | Passer d’une étape à l’autre. Balayer pour retrouver la liste et ses coches. |
| « Quelle heure est-il à Tokyo ? » | L’heure locale évolue avec l’horloge du système. |
| « Convertis 356 degrés Fahrenheit en Celsius. » | La réponse courte affiche 180 °C. |
| « Quelle météo à Montréal cet après-midi et cette semaine ? » puis « Et demain ? » | Avec [la version de roomkit-tools qui inclut la météo](../../README.md#direct-weather-forecasts), `get_weather` affiche la carte automatiquement, même si la recherche web est désactivée. Les flèches parcourent les prévisions reçues. La deuxième demande actualise la même carte. |
| « Cherche trois balades à Montréal et affiche les résultats. » | Toucher un titre pour lire le résumé puis revenir à la liste. |
| « Combien de temps à vélo entre le marché Jean-Talon et le parc Jarry ? » | Vérifier le départ, l’arrivée et la durée estimée si une source est disponible. |
| « Que contient mon agenda demain ? » puis « Quels sont mes rappels ? » | Avec les intégrations configurées, deux cartes distinctes montrent les éléments confirmés. Toucher une ligne pour consulter les détails. |
| « Quel est l’état des appareils du salon ? » | Une intégration domotique peut fournir les états. Toucher une ligne affiche les détails sans modifier l’appareil. |
| « Dessine un lac au lever du soleil. » | Avec la génération d’images activée, toucher l’aperçu pour l’agrandir ou l’enregistrer. |

Sans intégration personnelle, tu peux fournir les données directement. Essaie « Affiche un agenda d’exemple pour jeudi avec un café à 9 h et une réunion à 11 h, sans rien enregistrer ». Les cartes n’ajoutent aucun événement ni aucune alerte à elles seules.

Toucher l’horloge masque toutes les cartes. Raccrocher retire l’agenda, les rappels, la maison, le trajet et les images. La météo reste trois minutes. Les listes et recettes restent trente minutes après la dernière interaction. La croix ferme une carte immédiatement.

## Maquette interactive

Ouvrir [la maquette](mode-assistant.html) dans un navigateur. Garder `icones.js` dans le même dossier pour l’affichage hors ligne. Sur Mac, depuis la racine du projet, lancer `open artifacts/assistant-screen/mode-assistant.html`.

L’heure, la date et le décompte sont réels. La voix, le son, les messages, le PDF, les tâches et les autorisations sont simulés. Aucune commande ne s’exécute. La maquette fonctionne hors ligne et laisse les réglages et les conversations de RoomKit intacts.

## Suivre plusieurs tâches

1. **Toucher la sphère** pour simuler « Prépare ma randonnée de samedi ». Le trajet et le matériel apparaissent sur deux cartes. Pour démarrer immédiatement, choisir la même demande dans **Écrire**. Pendant le travail, toucher à nouveau la sphère pour demander où en sont les tâches.
2. **Balayer à gauche ou à droite** au doigt, à la souris ou au pavé tactile. Les flèches du clavier et les chevrons sous les cartes fonctionnent aussi. Toucher une carte latérale pour la centrer, puis la carte centrale pour ouvrir son suivi. L’arrivée d’un résultat ne change pas la sélection.
3. **Consulter une tâche** pendant qu’elle avance. Les deux tâches de randonnée se terminent au bout de 15 et 24 secondes. On peut en arrêter une, la relancer, lire un résultat ou retirer une carte terminée. Les autres tâches continuent pendant ce temps.
4. **Examiner une demande d’autorisation** sur la carte « Tests de l’appli ». Le premier geste montre l’action demandée. Le choix explicite vient ensuite. L’autorisation et le refus restent fictifs.
5. **Toucher l’horloge** pour masquer les titres et les raccourcis. Le compteur indique combien de tâches avancent, attendent une validation ou sont terminées. Le toucher réaffiche les cartes. Sans carte, la grande horloge reprend sa place.

## Autres interactions

1. La lune et le soleil changent le paysage. La commande du micro reste accessible en veille.
2. Pour le scénario de décompte, toucher la sphère puis **Essayer le minuteur** pendant l’écoute. Le décompte reste visible sous le raccourci Minuteur tant que les cartes sont affichées.
3. Pour une annonce de document, ouvrir **Activité → Le résumé est prêt → Simuler l’annonce vocale**.
4. **En présence d’autres personnes**, couper le micro, puis choisir **Écrire**. Essayer « Règle le volume à 30 % » et vérifier le curseur sous **Audio**.
5. **Pour retrouver la fenêtre compacte**, appuyer sur Échap depuis l’accueil ou utiliser les flèches de réduction en plein écran. Le bouton **Mode assistant** montre l’entrée proposée dans la fenêtre actuelle. Le navigateur peut intercepter la première pression sur Échap.

## Ce que RoomKit sait déjà faire

Le [catalogue de l’application](../../src/roomkit_assistant/tool_catalog.py) décrit 48 outils répartis en dix groupes. Le [moteur](../../src/roomkit_assistant/engine.py) sélectionne les outils proposés selon les réglages, la plateforme, la session et les dépendances. Le tableau décrit le code du projet. Il ne suppose aucun compte connecté.

| Groupe | Outils | Usage possible sur l’écran dédié |
| --- | ---: | --- |
| Informations | 3 | Consulter la date, l’heure et les informations sur RoomKit. |
| Conversation | 8 | Raccrocher, afficher les cartes de résultats et de musique, lancer, suivre et orienter une tâche, lister et changer les attitudes, nommer une voix. |
| Mémoire | 1 | Retrouver un échange si les conversations sont mémorisées. |
| Images | 1 | Créer ou retoucher une image avec un fournisseur configuré. |
| Bureau | 18 | Consulter le contexte partagé, l’écran, les caméras, la fenêtre active, la sélection et le presse-papiers. Prendre une photo, copier ou coller, gérer le son, la lecture et les minuteurs, lister et ouvrir des applications ou ouvrir une page. |
| Fichiers | 7 | Lister les dossiers autorisés, lire du texte ou un PDF, déplacer, copier, créer un dossier ou mettre à la corbeille. |
| Réseau local | 2 | Sur demande et avec activation explicite, lister les appareils qui se signalent et examiner les informations annoncées. Le pilotage d’ampoules ou d’un thermostat demanderait une intégration dédiée. |
| Téléphonie | 5 | Appeler avec confirmation, consulter l’état, raccrocher, naviguer dans un menu téléphonique et transférer avec autorisation. Fonction en préversion. |
| Météo | 1 | Obtenir les conditions et prévisions auprès du fournisseur choisi dans les réglages. |
| Web | 2 | Lancer une recherche et lire une page publique. |

Les [fonctions de conversation](../../docs/features.md) complètent les outils. RoomKit propose deux modes vocaux, la transcription, l’interruption, la reconnaissance de locuteurs selon le modèle, le texte, la dictée, les photos et l’historique. Il gère aussi des tâches en arrière-plan et des automatisations, dont les annonces vocales avec plages silencieuses. Les intégrations MCP et leurs interfaces, les commandes CLI, les compétences et les agents de programmation ACP dépendent de la configuration. La participation à un appel sur Mac utilise un pilote distinct de la téléphonie sortante.

### Vérifications lors de la création de la maquette

- Le modèle de réveil est présent et « OK RoomKit » passe la validation de phrase. Cette phrase sert d’exemple. Dans l’application, afficher la phrase configurée uniquement quand la détection locale fonctionne.
- Les 15 outils de [bureau](../../src/roomkit_assistant/desktop_tools.py) interrogés se déclarent disponibles, dont le son, les touches multimédias et les minuteurs. Le seizième, le contexte partagé, a son propre réglage. Aucune commande matérielle n’a été exécutée.
- Ces premières vérifications utilisaient la version 0.4.0 publiée de `roomkit-tools`. Les [rappels programmés](../../src/roomkit_assistant/scheduled_events.py) et [événements réseau](../../src/roomkit_assistant/network_events.py) signalent une source absente. Les composants de [téléphonie sortante](../../src/roomkit_assistant/phone_tools.py) manquent aussi. Ces fonctions restent hors de l’accueil. Les événements de fichiers et de téléchargements disposent de leur propre source.

## Notes de conception de la maquette initiale

La [fenêtre actuelle](../../src/roomkit_assistant/widgets/main_window.py) fixe la largeur à 420 px. Une vue plein écran séparée pourrait utiliser la même session, le même minuteur et la même conversation. Les signaux du moteur fournissent la transcription, les niveaux du micro et de la voix, l’avancement des outils et les interruptions. Les changements de vue devraient préserver les brouillons et les tâches.

Chaque carte suivrait l’identifiant de sa tâche, comme dans [Activité](../../src/roomkit_assistant/widgets/agent_activity.py). Les mises à jour des [tâches manuelles et automatisées](../../src/roomkit_assistant/conversation_tasks.py) et des agents ACP alimenteraient la vue. Le [suivi de progression](../../src/roomkit_assistant/task_progress.py) distingue les actions récentes, l’étape en cours, le temps depuis la dernière nouvelle et les autorisations en attente. Les segments correspondent uniquement aux étapes d’un plan partagé par l’agent. Un nombre d’actions ne donne aucune estimation du temps restant.

Les tâches manuelles, automatisées et de programmation peuvent continuer après la fin de Live tant que l’application reste ouverte. Un travail interne à une session Voice Channel peut être annulé quand cette session se ferme. La carte doit refléter le statut transmis par le moteur.

Dans une pièce partagée, garder les fichiers, extraits, photos, identités et demandes d’autorisation hors de la veille. La coupure du micro en veille devrait aussi suspendre le réveil local et empêcher les automatisations d’ouvrir une session audio. Pendant Live, la coupure concerne la voix entrante et laisse la réponse audible. Les confirmations sensibles, les réglages et les résultats longs restent dans la fenêtre personnelle.
