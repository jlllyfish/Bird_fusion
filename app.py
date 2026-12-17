"""
Flask app — Bird / Bridge Import RenoirRH Datas
"""

import os

# Désactiver le cache tldextract AVANT tout import pypac
os.environ["TLDEXTRACT_CACHE"] = "no"

import importlib.util
import logging
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

# ── base_dir + chargement dynamique de mapping.py ───────────────
# En exe (PyInstaller), mapping.py est normalement figé dans le
# bundle au moment du build. On le recharge ici depuis le disque
# (à côté de l'exe) AVANT tout import qui dépend de "mapping", pour
# pouvoir éditer le mapping sans devoir rebuilder.
base_dir = (
    Path(sys.executable).parent
    if getattr(sys, "frozen", False)
    else Path(__file__).parent
)

_external_mapping = base_dir / "mapping.py"
if _external_mapping.exists():
    _spec = importlib.util.spec_from_file_location("mapping", _external_mapping)
    _mapping_module = importlib.util.module_from_spec(_spec)
    sys.modules["mapping"] = _mapping_module
    _spec.loader.exec_module(_mapping_module)

import mapping  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from engine import Group, aggregate, build_preview  # noqa: E402
from flask import Flask, jsonify, render_template, request  # noqa: E402
from grist_client import (  # noqa: E402
    TABLE_ENV,
    TABLE_LABELS,
    _build_session,
    align_names,
    check_config,
    count_changes,
    count_rows,
    diff_snapshots,
    fetch_snapshot,
    send_rows,
    table_id,
)
from mapping import BATCH_SIZE, CASES, COLUMN_MAP  # noqa: E402

# ── Config ────────────────────────────────────────────────────
load_dotenv(base_dir / ".env", override=True)

# ── Logging ───────────────────────────────────────────────────
log_path = base_dir / "bird.log"
logging.basicConfig(
    filename=str(log_path),
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    encoding="utf-8",
)
log = logging.getLogger("bird")
log.info("=== Démarrage Bird ===")
log.info(f"base_dir: {base_dir}")
log.info(f"mapping.py: {'externe (' + str(_external_mapping) + ')' if _external_mapping.exists() else 'embarqué dans le bundle'}")
log.info(f"GRIST_URL: {os.getenv('GRIST_URL', 'NON DÉFINI')}")
log.info(f"GRIST_DOC_ID: {os.getenv('GRIST_DOC_ID', 'NON DÉFINI')}")
for _kind, _env in TABLE_ENV.items():
    log.info(f"{_env}: {table_id(_kind) or 'NON DÉFINI'}")
log.info(f"GRIST_API_KEY: {'défini' if os.getenv('GRIST_API_KEY') else 'NON DÉFINI'}")
log.info(f"PROXY_PAC_URL: {os.getenv('PROXY_PAC_URL', 'non défini')}")

# ── Flask ─────────────────────────────────────────────────────
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024

# ── Heartbeat ─────────────────────────────────────────────────
_last_ping = time.time()
_HEARTBEAT_TIMEOUT = 60


def _watch_heartbeat():
    global _HEARTBEAT_TIMEOUT
    time.sleep(30)
    _HEARTBEAT_TIMEOUT = 15
    while True:
        time.sleep(5)
        if time.time() - _last_ping > _HEARTBEAT_TIMEOUT:
            log.info("Heartbeat perdu — arrêt automatique")
            os._exit(0)


@app.route("/api/ping", methods=["POST"])
def ping():
    global _last_ping
    _last_ping = time.time()
    return "", 204


@app.route("/")
def index():
    ok, msg = check_config()
    log.info(f"check_config: ok={ok}, msg={msg}")
    all_sheets = []
    all_keys = []
    for case in CASES:
        for spec in case["roles"].values():
            all_sheets.append(spec["sheet"])
        all_keys.extend(case["full_key"])
    for profile in getattr(mapping, "SESSION_PROFILES", []):
        all_sheets.append(profile["main"])
        all_sheets.extend(profile["joins"])
    all_keys.extend(getattr(mapping, "SESSION_UPSERT_KEYS", []))
    mapping_info = {
        "sheets": list(dict.fromkeys(all_sheets)),
        "columns": {**COLUMN_MAP, **getattr(mapping, "SESSION_COLUMN_MAP", {})},
        "upsert_keys": list(dict.fromkeys(all_keys)),
    }
    return render_template(
        "index.html", grist_ok=ok, grist_msg=msg, mapping=mapping_info
    )


@app.route("/api/status")
def api_status():
    ok, msg = check_config()
    return jsonify({"ok": ok, "message": msg})


@app.route("/api/preview", methods=["POST"])
def api_preview():
    """Aperçu avant envoi : analyse les fichiers sans rien envoyer vers Grist."""
    files = request.files.getlist("files")
    if not files or all(f.filename == "" for f in files):
        return jsonify({"success": False, "error": "Aucun fichier reçu"}), 400

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            paths = []
            for f in files:
                if not f.filename:
                    continue
                dest = Path(tmpdir) / Path(f.filename).name
                f.save(dest)
                paths.append(dest)
            preview = build_preview(paths)
        return jsonify({"success": True, **preview})
    except Exception as e:
        log.exception("Erreur aperçu")
        return jsonify({"success": False, "error": str(e)}), 500


def _import_table(table: str, groups: list[Group]) -> dict:
    """Envoie les lots d'une table et compte lignes ajoutées / modifiées / inchangées."""
    insert_only = set(getattr(mapping, "INSERT_ONLY_COLS", ()))
    # État de la table avant l'envoi
    before = fetch_snapshot(table)
    before_total = len(before) if before is not None else count_rows(table)
    log.info(f"[{table}] Lignes Grist avant: {before_total}")
    if before is not None:
        for g in groups:
            g.rows = align_names(g.rows, g.keys, before)
    planned_modified = None
    if before is not None:
        existing = list(before.values())
        planned_modified = sum(
            count_changes(existing, g.rows, g.keys, insert_only)["modified"] for g in groups
        )

    total_sent = 0
    for g in groups:
        for i in range(0, len(g.rows), BATCH_SIZE):
            batch = g.rows[i : i + BATCH_SIZE]
            send_rows(table, batch, g.keys, insert_only)
            total_sent += len(batch)
            log.info(f"[{table}] Batch envoyé: {len(batch)} lignes")

    # État de la table après l'envoi
    after = fetch_snapshot(table)
    if before is not None and after is not None:
        # Comptage fiable : on compare ce que Grist contenait avant et après.
        cols = {c for g in groups for r in g.rows for c in r} - insert_only
        diff = diff_snapshots(before, after, cols)
        after_total = len(after)
        total_inserted = diff["inserted"]
        matched = max(total_sent - total_inserted, 0)
        modified = min(diff["modified"], matched)
        unchanged = matched - modified
        if planned_modified is not None and planned_modified != modified:
            log.warning(
                f"[{table}] Modifiées: {modified} (comparaison avant/après) "
                f"≠ {planned_modified} (comparaison par clés) — comptage avant/après retenu"
            )
    else:
        after_total = count_rows(table)
        total_inserted = max(after_total - before_total, 0)
        matched = max(total_sent - total_inserted, 0)
        if planned_modified is None:
            modified = unchanged = None
        else:
            modified = min(planned_modified, matched)
            unchanged = matched - modified
    # "À jour" seulement si les deux comptages Grist sont fiables
    up_to_date = (
        before is not None and after_total > 0 and total_inserted == 0 and modified == 0
    )
    log.info(
        f"[{table}] Résultat: {total_inserted} ajoutées, {modified} modifiées, "
        f"{unchanged} inchangées, à jour={up_to_date}"
    )

    keys = list(dict.fromkeys(k for g in groups for k in g.keys))
    return {
        "table": table,
        "table_label": TABLE_LABELS.get(table, table),
        "table_id": table_id(table),
        "labels": [g.label for g in groups],
        "files": [f for g in groups for f in g.files],
        "rows_processed": total_sent,
        "inserted": total_inserted,
        "modified": modified,
        "unchanged": unchanged,
        "up_to_date": up_to_date,
        "upsert": bool(keys),
        "upsert_keys": keys,
    }


@app.route("/api/import", methods=["POST"])
def api_import():
    files = request.files.getlist("files")
    if not files or all(f.filename == "" for f in files):
        return jsonify({"success": False, "error": "Aucun fichier reçu"}), 400

    results: list[dict] = []
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_paths = []
            for f in files:
                if not f.filename:
                    continue
                dest = Path(tmpdir) / Path(f.filename).name
                f.save(dest)
                tmp_paths.append(dest)
                log.info(f"Fichier reçu: {f.filename}")

            groups = aggregate(tmp_paths)
            log.info(f"Lots extraits: {len(groups)}")
            for i, g in enumerate(groups):
                log.info(f"  Lot {i + 1} [{g.table}] {g.label}: {len(g.rows)} lignes, clés={g.keys}")

        if not groups:
            log.warning("Aucun lot extrait")
            return jsonify(
                {
                    "success": False,
                    "error": "Aucune donnée extraite. Vérifiez que les fichiers déposés correspondent à un cas connu (voir mapping.py)",
                }
            ), 422

        not_configured = [t for t in dict.fromkeys(g.table for g in groups) if not table_id(t)]
        if not_configured:
            names = ", ".join(f"{TABLE_ENV.get(t, t)}" for t in not_configured)
            return jsonify(
                {"success": False, "error": f"Table non configurée : renseignez {names} dans le .env"}
            ), 422

        for table in dict.fromkeys(g.table for g in groups):
            try:
                results.append(_import_table(table, [g for g in groups if g.table == table]))
            except Exception as e:
                raise RuntimeError(
                    f"Table « {table_id(table)} » ({TABLE_LABELS.get(table, table)}) : {e}"
                ) from e

        return jsonify(
            {
                "success": True,
                "tables": results,
                "rows_processed": sum(r["rows_processed"] for r in results),
                "files_processed": len(tmp_paths),
            }
        )

    except Exception as e:
        log.error(f"Erreur import: {e}", exc_info=True)
        # Les tables déjà envoyées sont renvoyées pour que l'interface les affiche
        return jsonify({"success": False, "error": str(e), "tables": results}), 500


@app.route("/api/quit", methods=["POST"])
def quit_app():
    log.info("Arrêt demandé")

    def _shutdown():
        os._exit(0)

    threading.Timer(0.5, _shutdown).start()
    return jsonify({"ok": True})


def _open_browser():
    for _ in range(40):
        try:
            urllib.request.urlopen("http://localhost:5000", timeout=0.5)
            webbrowser.open("http://localhost:5000")
            log.info("Navigateur ouvert")
            return
        except Exception:
            time.sleep(0.3)


def _init_session():
    log.info("Initialisation session Grist...")
    _build_session()
    log.info("Session Grist prête")


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        threading.Thread(target=_init_session, daemon=True).start()
        threading.Thread(target=_open_browser, daemon=True).start()
        threading.Thread(target=_watch_heartbeat, daemon=True).start()
    app.run(debug=False, port=5000)
