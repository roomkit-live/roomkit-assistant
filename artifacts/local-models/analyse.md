# Uzu et bibliothèque de modèles locaux pour RoomKit Assistant

Étude du 15 décembre 2026 sur les versions locales de [RoomKit Assistant](../../pyproject.toml) `1d1820b`, [RoomKit Code](../../../roomkit-code/Cargo.toml) `35355c3`, [RoomKit GUI](../../../roomkit-gui/src/model_library.rs) `43f2ace` et [RoomKit Providers](../../../roomkit-providers/python/roomkit_providers/llm/uzu.py) `9b53dfe`. Les liens vers les autres dépôts supposent qu’ils sont voisins du dépôt Assistant.

## Décision proposée

Ajouter `uzu` comme troisième choix local dans le sélecteur de LLM. Conserver les configurations existantes et l’onglet **Models & components → LLMs**. Séparer la gestion des fichiers du choix du modèle utilisé par un rôle.

| Choix dans Assistant | Origine du modèle | Valeur du réglage |
| --- | --- | --- |
| vLLM / Ollama (`local`) | Serveur compatible OpenAI configuré par l’utilisateur | URL et nom du modèle |
| llama.cpp (`llamacpp`) | Hugging Face ou fichier GGUF local | `repo:quant` existant ou chemin exact |
| Uzu (`uzu`) | Catalogue Mirai, moteur embarqué | Identifiant du dépôt comme `trymirai/Qwen3.5-0.8B-M` |

Uzu peut prendre en charge le LLM de la chaîne vocale, le chat, les tâches écrites et les tâches déléguées à la voix. Le mode Realtime, la transcription et la synthèse vocale restent indépendants.

## Ce qui fonctionne déjà

- Dans l’environnement Python 3.12 d’Assistant, `roomkit==0.123.0` et `roomkit-providers==0.1.0a3` ont fait tourner Qwen3.5-0.8B-M sur Apple Silicon sous macOS 27.2.1. Test hors ligne sur une copie temporaire du modèle et du registre, avec une fenêtre de 8 192 jetons et la persistance du cache de conversation désactivée.
- La génération en flux a répondu correctement à une addition. Sous Qt hors écran et qasync, un `AIChannel` a appelé un outil fictif avec le bon argument et repris le code renvoyé dans sa réponse. Cela valide le chemin Python jusqu’au moteur. Il reste à tester l’application empaquetée, l’affichage à l’écran, les interruptions vocales, la vision et les sessions simultanées.
- `Uzu.available_models()` renvoie cinq entrées statiques. `await provider.list_models()` a renvoyé 30 entrées depuis la copie du registre local, dont 10 avec vision. Ces chiffres dépendent du registre. Aucune de ces listes ne constitue un inventaire des modèles installés.
- Les 140 tests ciblés existants passent dans les huit fichiers `test_gguf_models`, `test_llm_library`, `test_llamacpp`, `test_local_thinking`, `test_local_tool_hint`, `test_text_chat`, `test_vc_reasoning` et `test_features`. Ces tests couvrent le comportement actuel d’Assistant.

## La dépendance à traiter en premier

[Code](../../../roomkit-code/src/local_models/mirai.rs) utilise les [opérations Rust d’Uzu](../../../roomkit-providers/crates/roomkit-providers-uzu/src/native/library.rs) pour connaître la révision, la taille, l’état sur disque et les capacités. La [classe Python](../../../roomkit-providers/python/roomkit_providers/llm/uzu.py) installée offre déjà la génération et la découverte, mais il lui manque ces opérations.

| À exposer dans roomkit-providers | Utilisation dans Assistant |
| --- | --- |
| `managed_models()` | Inventaire fiable, avec taille éventuellement inconnue, édition, révision et état d’installation |
| `install_model(id, revision, …)` | Téléchargement explicite, progression en octets, annulation asyncio relayée au moteur et reprise |
| `remove_model(id, revision)` | Suppression sous verrou avec refus si la révision a changé ou si le modèle est utilisé |
| `UzuConfig.download_missing` | Désactiver l’installation implicite au premier message dans Assistant, comme dans [Code](../../../roomkit-code/src/providers/uzu.rs#L261) |

**Piège vérifié** — Avec la version Python installée, `UzuConfig(download_missing=False)` accepte l’argument mais l’omet de `model_dump()`. La [configuration Rust](../../../roomkit-providers/crates/roomkit-providers-uzu/src/lib.rs#L65) utilise alors sa valeur par défaut, activée. Tester la transmission jusqu’au moteur avec un modèle absent et vérifier qu’aucun téléchargement de poids ne démarre.

Conserver les poids dans le cache commun Mirai. Pour les transferts, utiliser l’identité `mirai://dépôt@révision`. Un exemple local illustre l’enjeu. Pour Qwen4-35B-A3B-M, le manifeste sur disque indique `4fd429fb` et le registre en cache `4d3b9b02`. La présence du dossier seule ne valide donc pas la révision. Le moteur peut réutiliser des fichiers inchangés. Vérifier aussi la [migration du cache Uzu 0.7.12](../../../roomkit-providers/crates/roomkit-providers-uzu/README.md) avant la première ouverture d’un ancien cache, car elle supprime le sous-dossier historique `models/mirai`.

## Parcours proposé

Reprendre les [actions de Code](../../../roomkit-code/src/profiles/ui/marketplace.rs) et la [présentation de GUI](../../../roomkit-gui/src/model_library.rs) dans les composants Qt existants.

1. **Découvrir** propose deux sources. Hugging Face conserve les recommandations, la recherche, le jeton pour les dépôts restreints et la comparaison des variantes GGUF. Mirai montre les éditions, la taille, les outils, la vision et le raisonnement selon le registre. Afficher les limites de contexte seulement si connues. Conserver l’estimation mémoire GGUF dans son périmètre.
2. **Installés** rassemble les deux sources avec leur moteur, les rôles configurés et une action **Utiliser pour…**. Depuis le choix d’un rôle, revenir à ce rôle. Depuis la bibliothèque, proposer les quatre destinations. Prévenir quand un changement affecte les rôles qui héritent de ce choix. Modifier les champs du dialogue en cours pour préserver les autres changements.
3. **Téléchargements** rassemble les transferts actifs et récents, avec progression, annulation et nouvelle tentative. Fermer les réglages laisse travailler l’application. Une installation terminée ne change aucun rôle.
4. **Supprimer** demande confirmation en précisant que le cache est partagé. Refuser si les fichiers sont chargés ou en cours de transfert. Si un rôle les référence, le signaler et proposer de changer de modèle avant suppression.

## Ordre de réalisation

1. **RoomKit Providers** — Exposer et tester les quatre éléments ci-dessus dans les liaisons Python. Publier une version consommable par Assistant. En parallèle, l’interface peut avancer avec un catalogue de test.
2. **Provider Assistant** — Ajouter la fabrique à import différé dans [providers](../../src/roomkit_assistant/providers/__init__.py), les champs modèle, contexte et raisonnement dans [LLMFields](../../src/roomkit_assistant/widgets/settings/llm_fields.py), les valeurs par rôle dans [settings](../../src/roomkit_assistant/settings.py) et la disponibilité dans [features](../../src/roomkit_assistant/features.py) et [text_chat](../../src/roomkit_assistant/text_chat.py). Déclarer une dépendance optionnelle propre à Uzu. Le paquet arrive aujourd’hui par l’option Phonon. Contrôler aussi le paquet PyInstaller et les indicateurs d’installation.
3. **Exécution** — Étendre [la gestion du contexte et du raisonnement](../../src/roomkit_assistant/engine_vc_helpers.py) et centraliser la décision d’envoyer les outils avant le chargement de MCP ou d’ACP. Appliquer les capacités du modèle sélectionné aux images et aux tâches qui exigent des outils. Garder le raisonnement désactivé par défaut pour la voix lorsque le modèle le permet. Distinguer la fenêtre configurée du maximum théorique. Préserver [l’héritage des tâches](../../src/roomkit_assistant/task_model.py).
4. **Bibliothèque** — Faire évoluer [LLMLibrary](../../src/roomkit_assistant/widgets/settings/llm_library_page.py) avec un adaptateur par source. Étendre [ModelDownloads](../../src/roomkit_assistant/widgets/settings/model_jobs.py), déjà attaché à l’application, avec nom, source, octets et historique borné. Actuellement, la réussite ou l’annulation retire l’état. [LibraryModel](../../src/roomkit_assistant/widgets/settings/model_library.py) suppose que l’inventaire et la suppression sont synchrones. Pour Mirai, utiliser un inventaire rafraîchi de façon asynchrone et une suppression asynchrone hors du rendu des lignes.

### Deux corrections GGUF à inclure

Cas reproduits sur des données synthétiques dans un répertoire temporaire.

- [group_quants](../../src/roomkit_assistant/gguf_models.py#L203) ne conserve qu’un des fichiers `A-Q4_K_M.gguf` et `B-Q4_K_M.gguf` dans un même dépôt. [Le scan local](../../src/roomkit_assistant/gguf_models.py#L408) déduplique aussi par quantification. Identifier une variante par dépôt, révision et chemin du premier fichier, puis résoudre les références historiques non ambiguës.
- [delete](../../src/roomkit_assistant/gguf_models.py#L475) a supprimé les deux liens vers un même fichier partagé par deux révisions, ainsi qu’un fichier annexe du dépôt. Reprendre les [protections de Code](../../../roomkit-code/src/local_models/cache/remove.rs) pour limiter la suppression aux fichiers sélectionnés et aux données sans autre référence. Conserver les vérifications de taille et SHA-256 et l’exclusion des modèles audio Phonon.

### Critères avant livraison

- Sur Mac Apple Silicon avec macOS 27 ou plus récent, tester explicitement la construction du provider. Sous Linux, la distribution Python standard examinée omet Vulkan. Activer Uzu uniquement si le moteur adéquat et Vulkan 1.3 sont disponibles. Préserver les réglages sur les machines incompatibles, sans proposer une réinstallation inutile.
- Tester les deux sources hors ligne, l’absence de modèle, le changement de révision, l’annulation suivie d’une reprise, la fermeture des réglages pendant un transfert et la suppression pendant une session. Une panne Mirai doit laisser Hugging Face utilisable.
- Vérifier les quatre rôles, leur héritage et les combinaisons avec les autres providers. Mesurer les chargements concurrents, le temps avant le premier son et l’interruption sous Qt. [Code isole Metal dans un processus sur macOS](../../../roomkit-code/src/providers/uzu/worker.rs). Évaluer ce besoin sur l’application graphique avant de reprendre cette architecture.
- Démarrer avec `persist_kv_cache=False` pour le cache de conversation. Si la persistance est ajoutée, isoler les fichiers par application, respecter le réglage de mémoire et les effacer avec la conversation comme [dans Code](../../../roomkit-code/src/sessions/artifacts.rs). Les poids téléchargés restent réutilisables indépendamment.
