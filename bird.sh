#!/usr/bin/env bash
# Lance Bird sous Linux / macOS.
# Au premier lancement : crée l'environnement Python (dossier venv/) et installe
# les dépendances. Ensuite : démarre Bird et ouvre le navigateur.
#   Utilisation :  bash bird.sh      (arrêt : Ctrl+C dans ce terminal)
set -e
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 est introuvable. Installez-le (ex. : sudo apt install python3 python3-venv)."
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 3.10 ou plus récent est nécessaire (version trouvée : $(python3 --version))."
  exit 1
fi

if [ ! -f .env ]; then
  echo "Fichier .env introuvable dans $(pwd)."
  echo "Copiez ici le fichier .env fourni (fichier caché : Ctrl+H dans le gestionnaire de fichiers),"
  echo "ou copiez .env.example en .env et renseignez-le."
  exit 1
fi

if [ ! -x venv/bin/python ]; then
  rm -rf venv
  if ! python3 -m venv venv; then
    rm -rf venv
    echo "Impossible de créer l'environnement Python. Installez le paquet venv :"
    echo "  sudo apt install python3-venv"
    exit 1
  fi
fi

if [ ! -f venv/.deps_ok ] || [ requirements.txt -nt venv/.deps_ok ]; then
  echo "Installation des dépendances (premier lancement, quelques instants)…"
  venv/bin/python -m pip install --quiet -r requirements.txt
  touch venv/.deps_ok
fi

# Ouvre le navigateur une fois le serveur démarré (si xdg-open est disponible)
if command -v xdg-open >/dev/null 2>&1; then
  ( sleep 2; xdg-open http://localhost:5000 >/dev/null 2>&1 || true ) &
fi

echo "Bird démarre sur http://localhost:5000 — arrêt : Ctrl+C"
exec venv/bin/python app.py
