"""Point d'entrée du RPM : les dépendances embarquées passent avant tout le reste."""
import sys

sys.path.insert(0, "/opt/nfs2s3/lib")

from nfs2s3.cli import main  # noqa: E402

sys.exit(main())
