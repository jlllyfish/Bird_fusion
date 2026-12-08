# ─────────────────────────────────────────────────────────────
#  MAPPING CONFIGURATION — Bird
# ─────────────────────────────────────────────────────────────
#
# Bird alimente DEUX tables Grist. Chaque fichier déposé est reconnu
# automatiquement (jamais par son nom de fichier) et envoyé vers sa table :
#
#   • table « participants » — données réparties sur PLUSIEURS FICHIERS
#     déposés ensemble : cas A / B / C (section ci-dessous)
#   • table « sessions »     — données réparties sur plusieurs ONGLETS d'UN
#     MÊME classeur : profils SESSION_PROFILES (section en fin de fichier)
#
# Les identifiants de tables Grist se règlent dans le .env :
#   GRIST_TABLE_PARTICIPANTS_ID et GRIST_TABLE_SESSIONS_ID
#
# ═════════════════════════════════════════════════════════════
#  TABLE « PARTICIPANTS » — jointure entre fichiers
# ═════════════════════════════════════════════════════════════
#
# Chaque fichier est identifié par son onglet + une colonne
# "distinctive" (présente uniquement dans ce fichier), car certains
# fichiers partagent le même nom d'onglet.
#
# Un "cas" (CASE_A, CASE_B) regroupe les rôles de fichiers attendus :
#   - "principal" : une ligne = une ligne Grist (table de base), TOUJOURS requis
#   - "fusion"    : vient COMPLÉTER le principal, même clé complète
#                   (mêmes Libellé/Stage/Session/Présentation[/Numero_de_periode]).
#                   Peut être marqué "optional": True — si absent du batch,
#                   les données du principal partent quand même vers Grist.
#   - "lookup"    : vient AJOUTER des colonnes via une clé réduite
#                   (join_key propre, différente de la clé complète).
#                   Peut aussi être marqué "optional": True.
#
# Le cas utilisé est déterminé automatiquement selon les fichiers
# reconnus dans le batch déposé (voir excel_reader.py).
# "table" désigne la table cible (« participants » par défaut).

# ── MAPPING COLONNES Excel → Grist ────────────────────────────
# Toutes les colonnes de tous les fichiers/cas, centralisées ici.
COLUMN_MAP: dict[str, str] = {
    "Stage":                                   "Stage",
    "Libellé":                                 "Libelle",
    "Session":                                 "Session",
    "Identifiant de la période":               "Numero_de_periode",
    "Présentation nom réelle":                 "Presentation_du_nom",
    "Présentation nom":                        "Presentation_du_nom",
    "Présentation du nom":                     "Presentation_du_nom",
    "Etat d'inscription à la période":         "Registration_Status",
    "Registration Status":                     "Registration_Status",
    "Primary Assignment Title":                "Etablissement",
    "Nombre heures présence par salarié":      "Nbre_heures_suivies",
    "Paid Hours":                               "Nbre_heures_suivies",
    "Nom participant":                         "Presentation_du_nom",
    "Mail participant":                        "Mail_agent_RenoirRH",
}

# ── FICHIER CSV OPTIONNEL : mails des participants ────────────
# Peut arriver en 4e fichier du cas A, en 3e fichier du cas B, ou seul.
# Onglet "__csv__" = marqueur interne pour les fichiers CSV (pas de vrai onglet).
CSV_MAIL_ROLE = {
    "sheet":      "__csv__",
    "detect_col": "Mail participant",
    "cols": ["Nom participant", "Mail participant"],
    "join_key": ["Presentation_du_nom"],
}

# ── CAS A : 3 fichiers (HRA-Par_période_de_formation / HRA-Par_session-periodes / HRA-Présence-Absence_periodes) ──
CASE_A = {
    "label": "Inscriptions · période de formation",
    "table": "participants",
    "full_key": ["Stage", "Session", "Presentation_du_nom", "Numero_de_periode"],
    "roles": {
        "principal": {
            "sheet":      "1.1 Inscription période de formation",
            "detect_col": "Etat d'inscription à la période",
            "cols": [
                "Libellé", "Stage", "Session",
                "Identifiant de la période",
                "Présentation nom réelle",
                "Etat d'inscription à la période",
            ],
        },
        "fusion": {
            "sheet":      "1.1 Inscription période de formation",
            "detect_col": "Nombre heures présence par salarié",
            "optional":   True,
            "cols": [
                "Libellé", "Stage", "Session",
                "Identifiant de la période",
                "Présentation nom",
                "Nombre heures présence par salarié",
            ],
        },
        "lookup": {
            "sheet":      "1.1 Individual Request",
            "detect_col": "Primary Assignment Title",
            "optional":   True,
            "cols": [
                "Libellé", "Stage", "Session",
                "Présentation du nom",
                "Primary Assignment Title",
            ],
            # Clé réduite utilisée pour ce lookup (sans Numero_de_periode)
            "join_key": ["Libelle", "Stage", "Session", "Presentation_du_nom"],
        },
    },
    "optional_roles": {
        "mail": CSV_MAIL_ROLE,
    },
}

# ── CAS B : 2 fichiers (HRA-Gérer_les_inscriptions / HRA-Présence-Absence_session) ──
CASE_B = {
    "label": "Inscriptions · session",
    "table": "participants",
    "full_key": ["Stage", "Session", "Presentation_du_nom"],
    "roles": {
        "principal": {
            # HRA-Gérer_les_inscriptions.xlsx
            "sheet":      "1.1 Individual Request",
            "detect_col": "Registration Status",
            "cols": [
                "Libellé", "Stage", "Session",
                "Présentation du nom",
                "Primary Assignment Title",
                "Registration Status",
            ],
        },
        "fusion": {
            # HRA-Présence-Absence_session.xlsx
            "sheet":      "1.1 Individual Request",
            "detect_col": "Paid Hours",
            "optional":   True,
            "cols": [
                "Libellé", "Stage", "Session",
                "Présentation du nom",
                "Paid Hours",
            ],
        },
    },
    "optional_roles": {
        "mail": CSV_MAIL_ROLE,
    },
}

# ── CAS C : le CSV de mails déposé seul ────────────────────────
CASE_C = {
    "label": "Mails des participants (CSV seul)",
    "table": "participants",
    "full_key": ["Presentation_du_nom"],
    "roles": {
        "principal": CSV_MAIL_ROLE,
    },
}

CASES = [CASE_A, CASE_B, CASE_C]

BATCH_SIZE: int = 500

# Colonnes à ne pas envoyer si elles valent None
# (évite d'écraser des données existantes avec des blancs)
SKIP_NONE_COLS: set[str] = {"Numero_de_periode", "Nbre_heures_suivies", "Etablissement", "Mail_agent_RenoirRH"}


# ═════════════════════════════════════════════════════════════
#  TABLE « SESSIONS » — jointure entre onglets d'un même classeur
# ═════════════════════════════════════════════════════════════
#
# Chaque profil définit :
#   "label"     : nom affiché dans l'aperçu
#   "detect"    : onglet dont la présence identifie ce type de fichier
#   "main"      : onglet principal (une ligne = une ligne Grist)
#   "main_cols" : colonnes à extraire de l'onglet principal
#   "joins"     : onglets secondaires à joindre sur SESSION_JOIN_KEY
#
# L'ordre des profils compte : le premier qui matche est utilisé.

# Clé de jointure commune aux onglets d'un classeur
SESSION_JOIN_KEY = ["Libellé", "Stage", "Session"]

SESSION_PROFILES = [
    {
        # Sessions AVEC périodes
        "table":     "sessions",
        "label":     "Sessions avec périodes",
        "detect":    "2.1 Période de la session",
        "main":      "2.1 Période de la session",
        "main_cols": [
            "Libellé", "Stage", "Session",
            "Période de la session",
            "Date de début", "Date de fin",
            "Etat de la période",
            "Nombre d'heures rémunérées / période",
            "Heure de début", "Heure de fin",
        ],
        "joins": {
            "Organiser des sessions": ["Participants maximum"],
            "1.1 Lieu de la session": ["Lieu de formation", "Code du lieu"],
        },
    },
    {
        # Sessions sans période — nb heures (onglet "Créer une session")
        "table":     "sessions",
        "label":     "Sessions sans période · nombre d'heures",
        "detect":    "Créer une session",
        "main":      "Créer une session",
        "main_cols": [
            "Libellé", "Stage", "Session",
            "Date de début", "Date de fin",
            "Nombre d'heures rémunérées",
            "Heure de début", "Heure de fin",
        ],
        "joins": {},
    },
    {
        # Sessions sans période — nb heures, export « Définir les sessions »
        # (même contenu que "Créer une session", autre nom d'onglet)
        "table":     "sessions",
        "label":     "Sessions sans période · nombre d'heures (Définir les sessions)",
        "detect":    "Définir les sessions",
        "main":      "Définir les sessions",
        "main_cols": [
            "Libellé", "Stage", "Session",
            "Date de début", "Date de fin",
            "Nombre d'heures rémunérées",
            "Heure de début", "Heure de fin",
        ],
        "joins": {},
    },
    {
        # Sessions sans période — standard (onglet "Organiser des sessions")
        "table":     "sessions",
        "label":     "Sessions sans période · standard",
        "detect":    "Organiser des sessions",
        "main":      "Organiser des sessions",
        "main_cols": [
            "Libellé", "Stage", "Session",
            "Date de début", "Date de fin",
            "Participants maximum", "Class Status",
        ],
        "joins": {
            "1.1 Lieu de la session": ["Lieu de formation", "Code du lieu"],
        },
    },
]

# Colonnes Excel → Grist (table « sessions »)
SESSION_COLUMN_MAP: dict[str, str] = {
    "Libellé":                              "Libelle",
    "Stage":                                "Stage",
    "Session":                              "Session",
    "Période de la session":                "N_periode",
    "Date de début":                        "Date_de_debut",
    "Date de fin":                          "Date_de_fin",
    "Etat de la période":                   "Etat_de_la_periode",
    "Class Status":                         "Etat_de_la_periode",
    "Nombre d'heures rémunérées / période": "Nombre_d_heures",
    "Nombre d'heures rémunérées":           "Nombre_d_heures",
    "Heure de début":                       "Heure_de_debut",
    "Heure de fin":                         "Heure_de_fin",
    "Participants maximum":                 "Participants_maximum",
    "Lieu de formation":                    "Lieu_de_formation",
    "Code du lieu":                         "Code_du_lieu",
}

# Clés d'upsert : 4 clés pour les fichiers avec périodes,
# 3 pour les fichiers sans période (N_periode est alors absent)
SESSION_UPSERT_KEYS: list[str] = ["Stage", "Session", "N_periode"]

# Colonnes envoyées à la CRÉATION d'une ligne seulement, jamais pour écraser une
# ligne existante (ex. libellé raccourci à la main dans Grist). Vider l'ensemble
# pour que le fichier écrase toujours ces colonnes.
INSERT_ONLY_COLS: set[str] = {"Libelle"}

# Colonnes à ne pas envoyer si elles valent None
SESSION_SKIP_NONE_COLS: set[str] = {"N_periode", "Nombre_d_heures", "Heure_de_debut", "Heure_de_fin"}
