"""python -m sauvegarde_bd : ouvre la fenêtre ; --cli pour la ligne de commande ;
--executer NOM pour lancer une tâche sans fenêtre (utilisé par le Planificateur de Windows)."""

import sys

if len(sys.argv) > 1 and sys.argv[1] == "--cli":
    from .cli import main
    sys.exit(main(sys.argv[2:]))

from .gui import main  # noqa: E402

sys.exit(main())
