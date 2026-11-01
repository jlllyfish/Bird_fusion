"""
Orchestration : répartit les fichiers déposés entre les deux moteurs de lecture
et les deux tables Grist.

  • excel_reader    — table « participants » : jointure ENTRE fichiers (cas A / B / C)
  • workbook_reader — table « sessions »     : jointure entre ONGLETS d'un même classeur

Un fichier est d'abord proposé aux cas « participants » ; ceux qui n'y trouvent
pas de rôle sont proposés aux profils « sessions » ; le reste est ignoré.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import excel_reader as er
import workbook_reader as wr
from grist_client import TABLE_ENV, TABLE_LABELS, table_id

log = logging.getLogger("bird")


@dataclass
class Group:
    """Lignes prêtes à envoyer vers une table Grist."""

    table: str
    label: str
    rows: list[dict]
    keys: list[str]
    files: list[str]


@dataclass
class _Analysis:
    files_content: dict
    case_match: tuple | None  # (case, {rôle: chemin}) ou None
    workbooks: list  # [(chemin, profil, onglets)]
    unrecognized: list  # [chemin]
    errors: list  # [(nom, message)]


def _analyse(filepaths: list[Path], with_errors: bool = False) -> _Analysis:
    errors: list[tuple[str, str]] = []
    files_content = er.load_files(filepaths, errors if with_errors else None)

    case_match = er.match_case(files_content)
    used = set(case_match[1].values()) if case_match else set()
    if case_match:
        log.info(
            f"Cas détecté: {case_match[0]['label']} — "
            + ", ".join(f"{r}={p.name}" for r, p in case_match[1].items())
        )
    else:
        log.info("Aucun cas « participants » reconnu dans ce lot")

    workbooks, unrecognized = [], []
    for path, sheets in files_content.items():
        if path in used:
            continue
        profile = wr.detect_profile(sheets)
        if profile:
            log.info(f"{path.name} → profil « {profile['detect']} »")
            workbooks.append((path, profile, sheets))
        else:
            log.warning(f"{path.name} non reconnu — onglets: {list(sheets)}")
            unrecognized.append(path)
    return _Analysis(files_content, case_match, workbooks, unrecognized, errors)


def aggregate(filepaths: list[Path]) -> list[Group]:
    """Lit les fichiers et retourne les lots à envoyer, un par cas / par classeur."""
    a = _analyse(filepaths)
    groups: list[Group] = []

    if a.case_match:
        case, assigned = a.case_match
        rows, keys = er.process_case(case, assigned, a.files_content)
        if rows:
            groups.append(
                Group(
                    table=case.get("table", "participants"),
                    label=case["label"],
                    rows=rows,
                    keys=keys,
                    files=[p.name for p in assigned.values()],
                )
            )

    for path, profile, sheets in a.workbooks:
        rows = wr.read_profile(profile, sheets)
        if not rows:
            log.warning(f"{path.name} : aucune ligne exploitable")
            continue
        keys = wr.effective_keys(rows)
        log.info(f"{path.name} → {len(rows)} lignes, clés: {keys}")
        groups.append(
            Group(
                table=profile.get("table", "sessions"),
                label=profile.get("label", profile["detect"]),
                rows=rows,
                keys=keys,
                files=[path.name],
            )
        )
    return groups


def _inventory(path: Path, sheets: dict) -> dict:
    return {"name": path.name, "sheets": ["CSV" if s == er.CSV_SHEET else s for s in sheets]}


def build_preview(filepaths: list[Path]) -> dict:
    """
    Aperçu avant envoi, sans rien envoyer vers Grist : une section par table
    cible (cas « participants » / classeurs « sessions »), plus les fichiers
    non reconnus et les blocages éventuels (table non configurée).
    """
    a = _analyse(filepaths, with_errors=True)
    sections: list[dict] = []

    if a.case_match:
        case, assigned = a.case_match
        sec = er.preview_case(case, assigned, a.files_content)
        sec.update(kind="case", table=case.get("table", "participants"))
        sections.append(sec)

    by_table: dict[str, dict] = {}
    for path, profile, sheets in a.workbooks:
        rows = wr.read_profile(profile, sheets)
        table = profile.get("table", "sessions")
        sec = by_table.get(table)
        if sec is None:
            sec = {"kind": "workbook", "table": table, "files": [], "total_rows": 0, "files_recognized": 0}
            by_table[table] = sec
            sections.append(sec)
        sec["files"].append(wr.preview_file(path, profile, sheets, rows))
        sec["total_rows"] += len(rows)
        sec["files_recognized"] += 1 if rows else 0

    blocked: list[str] = []
    for sec in sections:
        tid = table_id(sec["table"])
        sec["table_label"] = TABLE_LABELS.get(sec["table"], sec["table"])
        sec["table_id"] = tid
        if not tid:
            env = TABLE_ENV.get(sec["table"], "GRIST_TABLE_…_ID")
            blocked.append(
                f"Table « {sec['table_label']} » non configurée : renseignez {env} dans le .env "
                "pour pouvoir envoyer ces fichiers."
            )

    unrecognized = [_inventory(p, a.files_content[p]) for p in a.unrecognized]
    unrecognized += [{"name": n, "sheets": [], "error": e} for n, e in a.errors]

    log.info(
        f"Aperçu : {len(sections)} section(s), {len(unrecognized)} fichier(s) non reconnu(s), "
        f"{len(blocked)} blocage(s)"
    )
    return {
        "recognized": bool(sections),
        "sections": sections,
        "unrecognized": unrecognized,
        "blocked": blocked,
        "files_recognized": sum(s["files_recognized"] for s in sections),
        "total_rows": sum(s["total_rows"] for s in sections),
    }
