# Reconnaissance vocale locale avec Cohere Transcribe 2

Essai du 16 décembre 2026 sur Apple M5 Max, avec RoomKit 0.123.0, Sherpa-ONNX 2.0.4 et MLX Audio 0.6.12. Le prototype est indépendant des réglages de RoomKit Assistant.

## Ce que permet le modèle

[Cohere Transcribe 2](https://huggingface.co/CohereLabs/cohere-transcribe-2.0#limitations) traite un signal complet et accepte le français. Cohere indique que le modèle ne traite pas nativement un flux continu. Un serveur vLLM peut recevoir le son par WebSocket et le découper selon les silences. Pour afficher des mots avant la fin de chaque phrase, on peut également décoder plusieurs fois le début de la phrase.

Le test utilise la [conversion communautaire MLX 6 bits du modèle 2B](https://huggingface.co/mlx-community/cohere-transcribe-2.0-6bit), révision `5084d9c8cb806833dbd92568fb333dfb12a4c49a`. Les poids occupent environ 2,1 Go. Le processus [mlx_worker.py](mlx_worker.py) charge les poids locaux une fois sur le GPU et reçoit les échantillons par un canal local. Le français et le mode `clean` sont imposés.

## Deux stratégies avec la même interface RoomKit

[replay.py](replay.py) fournit deux implémentations de `STTProvider`. Chacune reçoit le même flux asynchrone de PCM 16 bits, mono à 16 kHz, par trames de 20 ms. Chaque fichier représente une seule prise de parole. Le premier décodage de préchauffage est exclu des mesures.

- `RepeatedSTT` confie à son moteur le début de la phrase chaque fois que 600 ms d’audio supplémentaire sont disponibles. Il limite le travail à une inférence à la fois et regroupe les nouvelles trames si le moteur prend du retard. Il redécode la phrase complète à la fin.
- `HybridSTT` donne les trames à Kroko FR et conserve le son pour Cohere. À la fin du flux, il attend que Kroko termine puis lance Cohere. Les deux stratégies n’émettent qu’un seul résultat final.

## Mesures sur quatre enregistrements synthétiques

Chaque case indique le délai avant le premier texte provisoire depuis le début du fichier, puis le délai entre la fin du fichier et le résultat final, en millisecondes. Le [journal complet](mesures.jsonl) contient les hypothèses successives.

| Exemple | Durée | Cohere répété | Kroko puis Cohere |
| --- | ---: | ---: | ---: |
| Minuterie, Amélie | 1,20 s | 690 / 128 | 1 285 / 171 |
| Minuterie, Jacques | 1,49 s | 676 / 99 | 1 480 / 128 |
| Rappel, Amélie | 4,13 s | 650 / 94 | 1 482 / 193 |
| Réservation, Amélie | 7,62 s | 659 / 128 | 1 490 / 282 |
| **Médianes** | | **668 / 114** | **1 481 / 182** |

Le premier texte peut encore changer. Pour la réservation, Cohere a affiché « 18h » à 4,287 s puis « 19h » à 4,894 s. Pour « Annule la minuterie », le résultat final est correct avec Amélie et devient « Salut la ministrie ! » avec Jacques. Kroko avait reconnu la commande de Jacques. Les deux parcours utilisent le même moteur final.

Ces chiffres mesurent un essai par fichier et par stratégie sur les mêmes phrases. Ils excluent le temps de détection de fin de parole, le micro, l’écho, le LLM et la synthèse vocale. Ils ne permettent pas de conclure sur la précision générale, les accents, les conversations longues ou le coût énergétique. Le premier décodage après installation a pris environ 2,16 s. Un préchauffage est donc utile.

## Intégration envisagée

1. Placer les stratégies génériques autour de `STTProvider` dans RoomKit. Mettre les adaptateurs propres à MLX Audio ou à Transformers dans `roomkit-providers`. Pour chaque modèle, vérifier les formats, langues et options exposés par son moteur. Un identifiant Hugging Face seul ne décrit pas cette interface.
2. Dans Assistant, brancher le moteur dans [la construction du STT](../../src/roomkit_assistant/engine_vc.py) et sélectionner un [détecteur de fin de parole](../../src/roomkit_assistant/vc_stt.py). Conserver des choix distincts pour le moteur, le modèle et la stratégie. Dans le catalogue, indiquer le type de streaming et le coût du téléchargement.
3. Pour la voix, vérifier le comportement en l’absence de résultat final. Dans RoomKit 0.123.0, le canal peut reprendre la dernière hypothèse provisoire. Une commande d’outil doit attendre une transcription validée. Pour la dictée, [DictationStream](../../src/roomkit_assistant/dictation_stream.py) conserve actuellement les résultats finaux. L’affichage du texte provisoire nécessite un chemin dédié.
4. Avant utilisation quotidienne, tester le micro, les interruptions et la charge simultanée avec Uzu et Phonon. Sur les phrases longues, limiter le calcul par des fenêtres chevauchantes et stabiliser les mots communs à plusieurs passes. Le prototype limite chaque passage à 35 s et traite les requêtes en série. Il faut aussi isoler les sessions et gérer les annulations et redémarrages du processus MLX.

## Reproduire sur Mac Apple Silicon

Depuis la racine d’Assistant, avec Kroko Streaming FR déjà installé, prévoir plusieurs Go libres. Le modèle et l’environnement temporaire du test ont été retirés. Ces commandes créent un environnement séparé. Le téléchargement du modèle est explicite.

```bash
work=$(mktemp -d)
uv venv --python .venv/bin/python "$work/venv"
uv pip install --python "$work/venv/bin/python" 'mlx-audio==0.6.12'
.venv/bin/hf download mlx-community/cohere-transcribe-2.0-6bit \
  --revision 5084d9c8cb806833dbd92568fb333dfb12a4c49a --local-dir "$work/model"

say -v Amélie -r 165 -o "$work/court_ca.aiff" 'Annule la minuterie.'
say -v Jacques -r 179 -o "$work/court.aiff" 'Annule la minuterie.'
say -v Amélie -r 165 -o "$work/sample.aiff" 'Demain matin à neuf heures, rappelle-moi de téléphoner au bureau de Montréal.'
say -v Amélie -r 174 -o "$work/long.aiff" 'Je voudrais réserver une table pour quatre personnes, vendredi prochain vers dix-neuf heures, dans un restaurant près du vieux port de Montréal.'
for name in court_ca court sample long; do
  afconvert -f WAVE -d LEI16@16000 -c 1 "$work/$name.aiff" "$work/$name.wav"
done
HF_HUB_OFFLINE=1 .venv/bin/python artifacts/cohere-asr/replay.py \
  "$work/venv/bin/python" "$work/model" "$work"/{court_ca,court,sample,long}.wav
```
