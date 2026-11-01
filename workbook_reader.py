"""
Lecture des classeurs « sessions » (ex-Bird 1) : jointure entre les ONGLETS
d'un même classeur, un fichier = un profil (voir SESSION_PROFILES dans mapping.py).

Travaille sur le contenu déjà lu par excel_reader (`sheets` = {onglet: (en-têtes, lignes)}).
"""

import logging
from pathlib import Path

import mapping as _mapping
from excel_reader import _fmt_value, _to_float_hours, _to_str_time

log = logging.getLogger("bird")

SESSION_PROFILES: list[dict] = getattr(_mapping, "SESSION_PROFILES", [])
SESSION_COLUMN_MAP: dict[str, str] = getattr(_mapping, "SESSION_COLUMN_MAP", {})
SESSION_JOIN_KEY: list[str] = getattr(_mapping, "SESSION_JOIN_KEY", [])
SESSION_UPSERT_KEYS: list[str] = getattr(_mapping, "SESSION_UPSERT_KEYS", [])
SESSION_SKIP_NONE_COLS: set[str] = getattr(_mapping, "SESSION_SKIP_NONE_COLS", set())

if not SESSION_PROFILES:
    log.warning(
        "mapping.py ne définit pas SESSION_PROFILES : les fichiers « sessions » "
        "ne seront pas reconnus (mapping.py trop ancien ?)"
    )

HOUR_COLUMNS = {"Nombre_d_heures"}
TIME_COLUMNS = {"Heure_de_debut", "Heure_de_fin"}
JOIN_KEY_GRIST = [SESSION_COLUMN_MAP[k] for k in SESSION_JOIN_KEY if k in SESSION_COLUMN_MAP]


def _convert(grist_col: str, val):
    if val is None:
        return None
    if grist_col in HOUR_COLUMNS:
        return _to_float_hours(val)
    if grist_col in TIME_COLUMNS:
        return _to_str_time(val)
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return val


def detect_profile(sheets: dict) -> dict | None:
    """
    Profil adapté au classeur (premier qui matche).
    Pour le profil « avec périodes », vérifie que des périodes existent réellement.
    """
    for profile in SESSION_PROFILES:
        if profile["detect"] not in sheets:
            continue
        if profile["detect"] == "2.1 Période de la session":
            headers, rows = sheets["2.1 Période de la session"]
            try:
                idx = headers.index("Période de la session")
            except ValueError:
                continue
            if not any(len(r) > idx and r[idx] not in (None, "") for r in rows):
                continue
        return profile
    return None


def _is_blank(row: tuple) -> bool:
    return all(c is None or c == "" for c in row)


def _join_key_indices(headers: list[str]) -> list[int] | None:
    try:
        return [headers.index(k) for k in SESSION_JOIN_KEY]
    except ValueError:
        return None


def _row_key(row: tuple, key_indices: list[int]) -> tuple:
    return tuple(str((row[i] if i < len(row) else "") or "").strip() for i in key_indices)


def _record(headers: list[str], row: tuple, wanted_cols: list[str]) -> dict:
    record: dict = {}
    for idx, excel_col in enumerate(headers):
        if excel_col not in wanted_cols:
            continue
        grist_col = SESSION_COLUMN_MAP.get(excel_col)
        if grist_col and idx < len(row):
            val = _convert(grist_col, row[idx])
            if val is not None or grist_col not in SESSION_SKIP_NONE_COLS:
                record[grist_col] = val
    return record


def _sheet_to_lookup(sheet: tuple, wanted_cols: list[str]) -> dict[tuple, dict]:
    """Onglet de jointure -> dict indexé sur la clé de jointure."""
    headers, rows = sheet
    key_indices = _join_key_indices(headers)
    if key_indices is None:
        return {}
    lookup: dict[tuple, dict] = {}
    for row in rows:
        if _is_blank(row):
            continue
        record = _record(headers, row, wanted_cols)
        lookup.setdefault(_row_key(row, key_indices), {}).update(record)
    return lookup


def read_profile(profile: dict, sheets: dict) -> list[dict]:
    """Lignes à envoyer pour un classeur de ce profil (jointures incluses)."""
    lookups = [
        _sheet_to_lookup(sheets[name], cols)
        for name, cols in profile["joins"].items()
        if name in sheets
    ]
    headers, rows = sheets[profile["main"]]
    key_indices = _join_key_indices(headers)
    if key_indices is None:
        return []

    rows_out = []
    for row in rows:
        if _is_blank(row):
            continue
        record = _record(headers, row, profile["main_cols"])
        join_key = _row_key(row, key_indices)
        for lookup in lookups:
            record.update(lookup.get(join_key, {}))
        if record:
            rows_out.append(record)
    return rows_out


def effective_keys(rows: list[dict]) -> list[str]:
    effective = [
        k for k in SESSION_UPSERT_KEYS if any(k in row and row[k] is not None for row in rows)
    ]
    return effective or SESSION_UPSERT_KEYS


# ── Aperçu avant envoi ─────────────────────────────────────────


def _describe_sheet(
    role: str,
    role_label: str,
    sheet_name: str,
    sheet: tuple,
    wanted_cols: list[str],
    key_cols: list[str],
    note: str,
) -> dict:
    """Décrit un onglet : colonnes lues, 1re valeur, colonne Grist cible."""
    headers, rows = sheet
    data_rows = [r for r in rows if not _is_blank(r)]
    col_indices = {h: i for i, h in enumerate(headers) if h}
    ordered = list(dict.fromkeys([*SESSION_JOIN_KEY, *wanted_cols]))

    columns: list[dict] = []
    missing: list[str] = []
    for excel_col in ordered:
        grist_col = SESSION_COLUMN_MAP.get(excel_col)
        if grist_col is None:
            continue
        idx = col_indices.get(excel_col)
        if idx is None:
            missing.append(excel_col)
            continue
        first = ""
        for row in data_rows:
            if idx < len(row):
                first = _fmt_value(_convert(grist_col, row[idx]))
                if first:
                    break
        columns.append(
            {"source": excel_col, "grist": grist_col, "first": first, "key": grist_col in key_cols}
        )

    return {
        "role": role,
        "role_label": role_label,
        "name": sheet_name,
        "rows": len(data_rows),
        "cols_read": len([h for h in headers if h]),
        "columns": columns,
        "ignored": [h for h in headers if h and h not in set(ordered)],
        "missing": missing,
        "note": note,
    }


def preview_file(path: Path, profile: dict, sheets: dict, rows: list[dict]) -> dict:
    """Aperçu d'un classeur « sessions » (rows = lignes déjà calculées par read_profile)."""
    warnings: list[str] = []
    main_sheet = sheets[profile["main"]]
    key_indices = _join_key_indices(main_sheet[0])
    main_keys = (
        [_row_key(r, key_indices) for r in main_sheet[1] if not _is_blank(r)]
        if key_indices is not None
        else []
    )

    described = [
        _describe_sheet(
            "main",
            "Onglet principal",
            profile["main"],
            main_sheet,
            profile["main_cols"],
            SESSION_UPSERT_KEYS,
            "Onglet principal : une ligne = une ligne Grist.",
        )
    ]
    if described[0]["missing"]:
        warnings.append(
            f"Onglet « {profile['main']} » : colonne(s) attendue(s) introuvable(s) : "
            f"{', '.join(described[0]['missing'])}."
        )

    for sheet_name, wanted_cols in profile["joins"].items():
        if sheet_name not in sheets:
            warnings.append(
                f"Onglet « {sheet_name} » absent : {', '.join(wanted_cols)} ne seront pas renseignés."
            )
            continue
        lookup = _sheet_to_lookup(sheets[sheet_name], wanted_cols)
        total = len(main_keys)
        matched = sum(1 for k in main_keys if k in lookup)
        desc = _describe_sheet(
            "join",
            "Jointure",
            sheet_name,
            sheets[sheet_name],
            wanted_cols,
            JOIN_KEY_GRIST,
            f"Jointure sur {' + '.join(SESSION_JOIN_KEY)} : {matched} / {total} lignes de l'onglet principal complétées.",
        )
        described.append(desc)
        if desc["missing"]:
            warnings.append(
                f"Onglet « {sheet_name} » : colonne(s) attendue(s) introuvable(s) : "
                f"{', '.join(desc['missing'])}."
            )
        if total and matched < total:
            gained = ", ".join(c["grist"] for c in desc["columns"] if not c["key"])
            warnings.append(
                f"{total - matched} ligne(s) sans correspondance dans « {sheet_name} » : "
                f"les valeurs déjà présentes dans Grist ({gained}) ne seront pas modifiées."
            )

    if not rows:
        warnings.append("Aucune ligne exploitable dans ce fichier.")
    return {
        "name": path.name,
        "profile_label": profile.get("label", profile["detect"]),
        "rows": len(rows),
        "upsert_keys": effective_keys(rows) if rows else SESSION_UPSERT_KEYS,
        "sheets": described,
        "warnings": warnings,
    }
