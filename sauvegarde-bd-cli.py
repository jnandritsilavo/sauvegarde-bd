"""Ligne de commande de SauvegardeBD : python sauvegarde-bd-cli.py --help"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sauvegarde_bd.cli import main  # noqa: E402

sys.exit(main())
