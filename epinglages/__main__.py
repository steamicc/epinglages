"""python3 -m epinglages preparer|publier <plan.json>, à la racine du dépôt à mettre à jour."""

import base64
import json
import os
import sys
import tempfile
from pathlib import Path

from .github import Depot, api
from .moteur import lire_plan, preparer, publier


def main():
    etape, chemin = sys.argv[1:]
    conf = json.loads(Path(".github/epinglages.json").read_text())
    nom, slug = os.environ["GITHUB_REPOSITORY"], os.environ["ROBOT"]
    depot = Depot(nom, conf["checks"], f"{slug}[bot]")
    if etape == "preparer":
        with tempfile.TemporaryDirectory() as t:
            Path(chemin).write_text(json.dumps(preparer(os.getcwd(), conf, depot, t), ensure_ascii=False))
        return
    if etape != "publier":
        sys.exit(__doc__)
    identite = f"{slug}[bot]", f"{api(f'users/{slug}%5Bbot%5D')['id']}+{slug}[bot]@users.noreply.github.com"
    # Le jeton passe par l'environnement de git : ni argument de commande, ni .git/config.
    secret = base64.b64encode(f"x-access-token:{os.environ['GH_TOKEN']}".encode()).decode()
    print(f"::add-mask::{secret}")
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                      GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {secret}")
    publier(os.getcwd(), lire_plan(chemin), depot, f"https://github.com/{nom}.git", identite)


main()
