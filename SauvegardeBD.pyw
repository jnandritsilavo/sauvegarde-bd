"""Double-cliquez sur ce fichier pour ouvrir SauvegardeBD (Python doit être installé)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sauvegarde_bd.gui import main  # noqa: E402

sys.exit(main())
