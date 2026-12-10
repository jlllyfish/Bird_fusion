# Bird — Bridge Import RenoirRH Datas

Application locale (Flask) qui importe des exports RenoirRH (Excel / CSV) dans **deux tables Grist** du même document, avec **upsert** :

| Table | Données | Jointure |
|---|---|---|
| **Participants** | inscriptions, présence, établissement, mails | entre **plusieurs fichiers** déposés ensemble |
| **Sessions** | dates, heures, lieu, participants maximum | entre les **onglets d'un même classeur** |

Les fichiers ne sont **jamais reconnus par leur nom**, mais par leurs onglets et leurs colonnes. On peut déposer en une seule fois des fichiers des deux familles : chacun part vers sa table.

## Fonctionnement

### Table « Participants » — jointure entre fichiers

Le cas est détecté automatiquement.

| Cas | Fichiers déposés | Rôle |
|---|---|---|
| **A** — inscriptions · période de formation | `HRA-Par_période_de_formation` (onglet `1.1 Inscription période de formation`, colonne `Etat d'inscription à la période`) | principal |
| | `HRA-Présence-Absence_périodes` (même onglet, colonne `Nombre heures présence par salarié`) | fusion, optionnel |
| | `HRA-Par_session-périodes` (onglet `1.1 Individual Request`, colonne `Primary Assignment Title`) | lookup, optionnel |
| **B** — inscriptions · session | `HRA-Gérer_les_inscriptions` (onglet `1.1 Individual Request`, colonne `Registration Status`) | principal |
| | `HRA-Présence-Absence_session` (même onglet, colonne `Paid Hours`) | fusion, optionnel |
| **C** — mails seuls | `Mails.csv` | principal |

Le **CSV des mails** (séparateur `;`, encodage cp1252) est optionnel dans les cas A et B : `Nom participant` est rapproché de `Présentation du nom`, et `Mail participant` alimente `Mail_agent_RenoirRH`.

Si un fichier optionnel est absent, les données des autres fichiers partent quand même vers Grist. Les valeurs vides **n'écrasent pas** les données déjà présentes dans Grist (`SKIP_NONE_COLS`).

> Limite connue : le fichier Présence-Absence déposé **seul** n'est pas importable (c'est un rôle de fusion, il lui faut un fichier principal).

Colonnes Grist alimentées : `Stage`, `Libelle`, `Session`, `Numero_de_periode` (cas A), `Presentation_du_nom`, `Etablissement`, `Registration_Status`, `Nbre_heures_suivies`, `Mail_agent_RenoirRH`. Clés d'upsert : `Stage`, `Session`, `Presentation_du_nom` (+ `Numero_de_periode` dans le cas A). `Libelle` n'est pas une clé : un libellé raccourci dans Grist ne crée donc pas de doublon, et il n'est écrit qu'à la création de la ligne (`INSERT_ONLY_COLS` dans `mapping.py`).

### Table « Sessions » — jointure entre onglets

Un classeur = un profil, détecté par son onglet principal (le premier profil qui correspond est utilisé) :

| Profil | Onglet principal | Onglets joints (sur `Libellé` + `Stage` + `Session`) |
|---|---|---|
| Sessions avec périodes | `2.1 Période de la session` (au moins une période renseignée) | `Organiser des sessions`, `1.1 Lieu de la session` |
| Sessions sans période · nombre d'heures | `Créer une session` | — |
| Sessions sans période · standard | `Organiser des sessions` | `1.1 Lieu de la session` |

Colonnes Grist alimentées : `Libelle`, `Stage`, `Session`, `N_periode`, `Date_de_debut`, `Date_de_fin`, `Etat_de_la_periode`, `Nombre_d_heures`, `Heure_de_debut`, `Heure_de_fin`, `Participants_maximum`, `Lieu_de_formation`, `Code_du_lieu`. Clés d'upsert : `Stage`, `Session` (+ `N_periode` pour les sessions avec périodes). `Libelle` n'est pas une clé et n'est écrit qu'à la création de la ligne (`INSERT_ONLY_COLS` dans `mapping.py`).

### Aperçu avant envoi

Dès que des fichiers sont déposés, Bird affiche un aperçu **sans rien envoyer**, une section par table : cas ou profil détecté, nombre de lignes, et pour chaque fichier (ou onglet) les colonnes lues, leur **première valeur** et la **colonne Grist** de destination. Les rapprochements incomplets (lignes sans correspondance, onglet de jointure absent, colonne attendue absente) et les fichiers non reconnus (ignorés) sont signalés. Le bouton « Envoyer vers Grist » n'est actif que si l'aperçu est valide et que les tables concernées sont configurées.

### Résultat de l'envoi

Pour chaque table : lignes **ajoutées**, **modifiées** et **inchangées**. Si rien n'a changé : « Table « … » déjà à jour ». Si la table Grist ne peut pas être relue avant l'envoi, seul le total traité est affiché (jamais de faux « à jour »). Si l'envoi échoue sur une table, celles déjà envoyées restent affichées avec l'erreur.

## Installation et lancement (Windows / Linux / macOS)

Python 3.10 ou supérieur.

```bash
python3 -m venv venv
source venv/bin/activate          # Windows : venv\Scripts\activate
pip install -r requirements.txt
python3 app.py
```

Puis ouvrir <http://localhost:5000> (le navigateur ne s'ouvre automatiquement qu'avec l'exe). Arrêt : `Ctrl+C`.

### Linux / macOS : lanceur `bird.sh`

```bash
bash bird.sh
```

Au premier lancement, le script crée l'environnement Python (`venv/`) et installe les dépendances (accès internet requis), puis démarre Bird et ouvre le navigateur. Il faut un fichier `.env` dans le dossier (voir plus bas) ; sur Debian/Ubuntu, le paquet `python3-venv` doit être installé. Arrêt : `Ctrl+C`.

## Configuration Grist

Copier `.env.example` en `.env` à côté de `app.py` :

```dotenv
GRIST_URL=https://grist.numerique.gouv.fr
GRIST_API_KEY=...
GRIST_DOC_ID=...
GRIST_TABLE_PARTICIPANTS_ID=...
GRIST_TABLE_SESSIONS_ID=...
# PROXY_PAC_URL=...   (optionnel)
```

Les deux tables sont dans le **même document**. On peut ne renseigner que celle qu'on alimente : un fichier destiné à une table non configurée bloque l'envoi, avec un message explicite.

> **Migration depuis Bird 1 / Bird 2** : l'ancienne variable `GRIST_TABLE_ID` n'est **plus utilisée** (elle désignait la table sessions dans Bird 1 et la table participants dans Bird 2). La renommer en `GRIST_TABLE_SESSIONS_ID` ou `GRIST_TABLE_PARTICIPANTS_ID` selon le cas.

Le fichier `.env` est prioritaire sur les valeurs par défaut de `grist_client.py` (`_DEFAULT_GRIST_*`).

### Distribuer sans `.env` (exe)

Pour qu'un agent n'ait aucun fichier de configuration à gérer, renseigner **en local, juste avant le build**, les constantes `_DEFAULT_GRIST_URL`, `_DEFAULT_GRIST_API_KEY`, `_DEFAULT_GRIST_DOC_ID`, `_DEFAULT_GRIST_TABLE_PARTICIPANTS_ID`, `_DEFAULT_GRIST_TABLE_SESSIONS_ID` (et `_DEFAULT_PROXY_PAC_URL`) dans `grist_client.py`.

> ⚠️ **Ne jamais committer ces constantes remplies** : elles contiennent le jeton API. Dans git, elles doivent rester vides.

## Modifier le mapping

Tout est dans `mapping.py` : correspondance colonnes → Grist, cas « participants » (`CASE_A/B/C`, `COLUMN_MAP`), profils « sessions » (`SESSION_PROFILES`, `SESSION_COLUMN_MAP`), clés d'upsert, colonnes à ne pas écraser par du vide. Chaque cas ou profil désigne sa table (`"table": "participants"` ou `"sessions"`).

Avec l'exe, un `mapping.py` placé **à côté de `Bird.exe`** est chargé à la place de celui embarqué : pas besoin de rebuilder pour corriger un mapping (le log indique la source utilisée). Après une mise à jour de Bird, **remplacer aussi ce `mapping.py`** : un ancien fichier sans `SESSION_PROFILES` ne reconnaît plus les fichiers « sessions » (un avertissement est écrit dans `bird.log`).

## Build de l'exécutable (Windows)

```powershell
pip install pyinstaller
Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
pyinstaller --clean bird.spec
```

Résultat : `dist/Bird.exe`. Rappel : renseigner les `_DEFAULT_GRIST_*` avant le build (voir plus haut), et ne pas les committer.

## Diagnostic

```bash
python3 check_grist.py
```

Vérifie la connexion, les tables et les identifiants de colonnes Grist des deux tables configurées (lit le `.env` à côté du script).

## Logs

`bird.log` est écrit à côté de `app.py` (ou de l'exe) : fichiers reçus, onglets lus, cas ou profil détecté, rôles optionnels absents, lots envoyés par table.

## Sécurité et données personnelles

- Les exports RenoirRH contiennent des données personnelles : le `.gitignore` exclut `*.xlsx`, `*.xls`, `*.xlsm` et `*.csv`. Ne jamais les versionner.
- Ne jamais committer `.env`, `bird.log` ni un `grist_client.py` contenant le jeton.

## Structure

```
app.py              Flask, routes, heartbeat, chargement de mapping.py externe
engine.py           Répartit les fichiers entre les deux lecteurs et les deux tables
excel_reader.py     Table « participants » : lecture xlsx/csv, détection du cas, jointure entre fichiers
workbook_reader.py  Table « sessions » : détection du profil, jointure entre onglets
grist_client.py     Connexion API Grist (multi-tables), upsert par lots, comptage des changements
mapping.py          Mapping colonnes, cas, profils, clés
check_grist.py      Diagnostic Grist
bird.spec           Build PyInstaller
templates/ static/  Interface (palette jaune / noir)
```

## Évolutions prévues

- v5.0 : version navigateur (Nubo / ProConnect).

Draaf Occitanie — SRFD — 2026
