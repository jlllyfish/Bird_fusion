"""
Grist API client — INSERT et UPSERT
Gestion du proxy PAC optionnel via .env
"""

import os
import sys
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import requests
import urllib3
from dotenv import load_dotenv

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Désactiver le cache tldextract AVANT import pypac
os.environ["TLDEXTRACT_CACHE"] = "no"

try:
    from pypac import get_pac
    from pypac.resolver import ProxyResolver

    PYPAC_AVAILABLE = True
except ImportError:
    PYPAC_AVAILABLE = False

base_dir = (
    Path(sys.executable).parent
    if getattr(sys, "frozen", False)
    else Path(__file__).parent
)
load_dotenv(base_dir / ".env", override=True)

# ── Valeurs par défaut intégrées au build ───────────────────────
# Utilisées UNIQUEMENT si absentes du .env / de l'environnement.
# Permet de distribuer l'exe SANS fichier .env à côté (le jeton est
# alors figé dans le binaire au moment du build → à rebuilder si le
# jeton change). Laisser vide pour garder le comportement .env-only.
# ⚠ À remplir juste avant le build, ne pas committer avec une vraie valeur.
_DEFAULT_GRIST_URL = ""
_DEFAULT_GRIST_API_KEY = ""
_DEFAULT_GRIST_DOC_ID = ""
_DEFAULT_GRIST_TABLE_PARTICIPANTS_ID = ""
_DEFAULT_GRIST_TABLE_SESSIONS_ID = ""
_DEFAULT_PROXY_PAC_URL = ""

GRIST_URL = os.getenv("GRIST_URL", _DEFAULT_GRIST_URL).rstrip("/")
GRIST_API_KEY = os.getenv("GRIST_API_KEY", _DEFAULT_GRIST_API_KEY)
GRIST_DOC_ID = os.getenv("GRIST_DOC_ID", _DEFAULT_GRIST_DOC_ID)
PROXY_PAC_URL = os.getenv("PROXY_PAC_URL", _DEFAULT_PROXY_PAC_URL)

# Propager les valeurs résolues (avec fallback appliqué) dans
# l'environnement, pour que le reste de l'app (logs de app.py) les voie.
os.environ.setdefault("GRIST_URL", GRIST_URL)
os.environ.setdefault("GRIST_API_KEY", GRIST_API_KEY)
os.environ.setdefault("GRIST_DOC_ID", GRIST_DOC_ID)
os.environ.setdefault("PROXY_PAC_URL", PROXY_PAC_URL)

# ── Tables Grist ────────────────────────────────────────────────
# Bird alimente deux tables du même document. Les cas / profils de
# mapping.py désignent leur table par un nom logique ("participants",
# "sessions") ; les identifiants Grist se règlent ici (via .env).
TABLE_ENV = {
    "participants": "GRIST_TABLE_PARTICIPANTS_ID",
    "sessions": "GRIST_TABLE_SESSIONS_ID",
}
_TABLE_DEFAULTS = {
    "participants": _DEFAULT_GRIST_TABLE_PARTICIPANTS_ID,
    "sessions": _DEFAULT_GRIST_TABLE_SESSIONS_ID,
}
TABLE_LABELS = {"participants": "Participants", "sessions": "Sessions"}
TABLES = {k: os.getenv(env, _TABLE_DEFAULTS[k]) for k, env in TABLE_ENV.items()}
for _k, _env in TABLE_ENV.items():
    os.environ.setdefault(_env, TABLES[_k])


def table_id(table: str) -> str:
    """Identifiant Grist de la table logique ("" si non configurée)."""
    return TABLES.get(table, "")

_session = None
_session_lock = threading.Lock()


def _build_session() -> requests.Session:
    global _session
    with _session_lock:
        if _session is not None:
            return _session

        if PROXY_PAC_URL and PYPAC_AVAILABLE:
            try:
                pac = get_pac(url=PROXY_PAC_URL)
                resolver = ProxyResolver(pac=pac)
                proxies = resolver.get_proxy_for_requests(GRIST_URL)
                print(f"[INFO] Proxies détectés: {proxies}")

                proxy_url = (
                    proxies.get("https") or proxies.get("http") if proxies else None
                )

                if not proxy_url or proxy_url == "DIRECT":
                    print("[INFO] PAC indique DIRECT — connexion directe")
                    _session = requests.Session()
                else:
                    # Utiliser requests directement avec le proxy — évite tldextract
                    sess = requests.Session()
                    sess.proxies.update({"http": proxy_url, "https": proxy_url})
                    sess.get(GRIST_URL, timeout=5)
                    print(f"[INFO] Proxy actif : {proxy_url}")
                    _session = sess

            except Exception as e:
                print(f"[WARN] Proxy PAC échoué ({e}) — connexion directe")
                _session = requests.Session()

        elif PROXY_PAC_URL and not PYPAC_AVAILABLE:
            print("[WARN] pypac non installé — connexion directe")
            _session = requests.Session()
        else:
            print("[INFO] Connexion directe")
            _session = requests.Session()

        return _session


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {GRIST_API_KEY}",
        "Content-Type": "application/json",
    }


def _records_url(table: str) -> str:
    return f"{GRIST_URL}/api/docs/{GRIST_DOC_ID}/tables/{table_id(table)}/records"


def count_rows(table: str) -> int:
    try:
        resp = _build_session().get(
            _records_url(table),
            headers=_headers(),
            params={"fields": "id"},
            timeout=15,
        )
        if not resp.ok:
            return 0
        return len(resp.json().get("records", []))
    except Exception:
        return 0


def fetch_snapshot(table: str) -> dict[int, dict] | None:
    """État de la table Grist : {id de ligne: {colonne: valeur}}. None si la lecture échoue."""
    try:
        resp = _build_session().get(_records_url(table), headers=_headers(), timeout=60)
        if not resp.ok:
            return None
        return {r["id"]: r.get("fields", {}) for r in resp.json().get("records", [])}
    except Exception:
        return None


def fetch_records(table: str) -> list[dict] | None:
    """Toutes les lignes de la table Grist ({colonne: valeur}). None si la lecture échoue."""
    snap = fetch_snapshot(table)
    return None if snap is None else list(snap.values())


def _cmp(value):
    """Valeur normalisée pour comparer une valeur à envoyer avec celle de Grist."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    return value


def _iso_to_epoch(text: str) -> float | None:
    """Date/heure ISO -> secondes (UTC), comme les colonnes Date de Grist."""
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _same(sent, current) -> bool:
    a, b = _cmp(sent), _cmp(current)
    if a == b:
        return True
    # Colonne Date Grist : renvoyée en secondes alors qu'on envoie une date ISO
    if isinstance(a, str) and isinstance(b, float):
        return _iso_to_epoch(a) == b
    return False


def count_changes(
    existing: list[dict], rows: list[dict], upsert_keys: list[str], ignore=()
) -> dict:
    """
    Compare les lignes à envoyer avec la table Grist actuelle, sans rien écrire.
    `ignore` : colonnes jamais écrasées (envoyées à la création seulement).
    Retourne {"added": n, "modified": n, "unchanged": n}.
    """
    index: dict[tuple, list[dict]] = {}
    for rec in existing:
        key = tuple(_cmp(rec.get(k)) for k in upsert_keys)
        index.setdefault(key, []).append(rec)

    added = modified = unchanged = 0
    for row in rows:
        matches = index.get(tuple(_cmp(row.get(k)) for k in upsert_keys))
        if not matches:
            added += 1
        elif any(
            not _same(row[c], rec.get(c)) for rec in matches for c in row if c not in ignore
        ):
            modified += 1
        else:
            unchanged += 1
    return {"added": added, "modified": modified, "unchanged": unchanged}


def _name_norm(value) -> str:
    """Nom sans virgule, espaces unifiés, casse ignorée (voir excel_reader._norm_name)."""
    text = unicodedata.normalize("NFKC", str(value)).replace(",", " ")
    return " ".join(text.split()).casefold()


def _ctx_norm(value):
    """Valeur de clé normalisée (nombres comparés comme nombres, texte sans casse)."""
    value = _cmp(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value.strip().casefold()
    return value


def align_names(rows: list[dict], upsert_keys: list[str], existing: dict) -> list[dict]:
    """
    Aligne `Presentation_du_nom` sur l'écriture déjà présente dans Grist.
    « BAROCCI, Margot » / « BAROCCI Margot » / « Barocci, Margot » désignent la même
    personne : si Grist contient déjà cette personne (mêmes autres clés) sous une autre
    écriture, on envoie cette écriture-là, sinon la ligne créerait un doublon.
    Écriture identique ou personne inconnue : ligne inchangée.
    """
    name_col = "Presentation_du_nom"
    if name_col not in upsert_keys or not existing:
        return rows
    others = [k for k in upsert_keys if k != name_col]

    index: dict[tuple, set] = {}
    for rec in existing.values():
        name = rec.get(name_col)
        if not name or not isinstance(name, str):
            continue
        ctx = tuple(_ctx_norm(rec.get(k)) for k in others)
        index.setdefault((ctx, _name_norm(name)), set()).add(name)

    out = []
    for row in rows:
        name = row.get(name_col)
        if not name:
            out.append(row)
            continue
        ctx = tuple(_ctx_norm(row.get(k)) for k in others)
        spellings = index.get((ctx, _name_norm(name)), set())
        if not spellings or name in spellings:
            out.append(row)
        else:
            for spelling in sorted(spellings):
                out.append({**row, name_col: spelling})
    return out


def diff_snapshots(before: dict, after: dict, columns) -> dict:
    """
    Compare l'état de la table Grist avant et après l'envoi.
    C'est Grist qui a fait le rapprochement des lignes : on se contente de voir
    quelles lignes (même id) ont changé sur les colonnes envoyées.
    Retourne {"inserted": n, "modified": n}.
    """
    inserted = len(after.keys() - before.keys())
    modified = 0
    for rid in before.keys() & after.keys():
        b, a = before[rid], after[rid]
        if any(_cmp(b.get(c)) != _cmp(a.get(c)) for c in columns):
            modified += 1
    return {"inserted": inserted, "modified": modified}


def _put_records(session, table: str, records: list[dict], extra: dict | None = None):
    params = {"allow_empty_require": "1", **(extra or {})}
    resp = session.put(
        _records_url(table),
        json={"records": records},
        headers=_headers(),
        params=params,
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"Grist {resp.status_code}: {resp.text}")


def send_rows(
    table: str, rows: list[dict], upsert_keys: list[str], insert_only=()
) -> dict:
    """
    Envoie les lignes (upsert si `upsert_keys`, sinon ajout simple).
    `insert_only` : colonnes écrites à la création d'une ligne seulement ; une ligne
    déjà présente dans Grist ne les voit pas modifiées (deux passes : création seule,
    puis mise à jour seule sans ces colonnes).
    """
    if not rows:
        return {"rows_sent": 0}

    session = _build_session()

    if upsert_keys:
        skip_on_update = [
            c for c in insert_only if c not in upsert_keys and any(c in r for r in rows)
        ]

        def build(skip=()):
            return [
                {
                    "require": {k: row[k] for k in upsert_keys if k in row},
                    "fields": {
                        k: v
                        for k, v in row.items()
                        if k not in upsert_keys and k not in skip
                    },
                }
                for row in rows
            ]

        if skip_on_update:
            _put_records(session, table, build(), {"noupdate": "1"})  # création seule
            _put_records(session, table, build(skip_on_update), {"noadd": "1"})  # mise à jour seule
        else:
            _put_records(session, table, build())
    else:
        resp = session.post(
            _records_url(table),
            json={"records": [{"fields": r} for r in rows]},
            headers=_headers(),
            timeout=30,
        )
        if not resp.ok:
            raise RuntimeError(f"Grist {resp.status_code}: {resp.text}")

    return {"rows_sent": len(rows)}


def fetch_columns(table: str) -> list[str]:
    url = f"{GRIST_URL}/api/docs/{GRIST_DOC_ID}/tables/{table_id(table)}/columns"
    resp = _build_session().get(url, headers=_headers(), timeout=10)
    if not resp.ok:
        raise RuntimeError(f"Grist {resp.status_code}: {resp.text}")
    return [c["id"] for c in resp.json().get("columns", [])]


def fetch_doc_name() -> str:
    url = f"{GRIST_URL}/api/docs/{GRIST_DOC_ID}"
    resp = _build_session().get(url, headers=_headers(), timeout=10)
    if not resp.ok:
        return GRIST_DOC_ID
    return resp.json().get("name", GRIST_DOC_ID)


def check_config() -> tuple[bool, str]:
    missing = []
    if not GRIST_URL:
        missing.append("GRIST_URL")
    if not GRIST_API_KEY:
        missing.append("GRIST_API_KEY")
    if not GRIST_DOC_ID:
        missing.append("GRIST_DOC_ID")
    configured = [k for k in TABLES if TABLES[k]]
    if not configured:
        missing.append("GRIST_TABLE_PARTICIPANTS_ID et/ou GRIST_TABLE_SESSIONS_ID")
    if missing:
        msg = f"Variables manquantes : {', '.join(missing)}"
        if os.getenv("GRIST_TABLE_ID"):
            msg += (
                "\nGRIST_TABLE_ID n'est plus utilisée : la renommer en "
                "GRIST_TABLE_PARTICIPANTS_ID ou GRIST_TABLE_SESSIONS_ID."
            )
        return False, msg
    try:
        lines = []
        for kind in configured:
            try:
                fetch_columns(kind)
            except Exception as e:
                return False, f"Table « {TABLES[kind]} » ({TABLE_LABELS[kind]}) : {e}"
            lines.append(f"{TABLE_LABELS[kind]} : {TABLES[kind]}")
        doc_name = fetch_doc_name()
        return True, "\n".join([doc_name, *lines])
    except Exception as e:
        return False, str(e)
