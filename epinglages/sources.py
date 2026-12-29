"""Sources à suivre : connaître la dernière version, puis l'écrire dans le dépôt.

Trois types, déclarés dans .github/epinglages.json :
- release  : dernière release d'un dépôt, un fichier joint, version et sha256 dans un JSON ;
- npm      : paquets montés ensemble, avec contrôle de la provenance ;
- commande : le dépôt fournit `verifier` (écrit {"ancienne", "nouvelle"} en JSON) et `appliquer`.

Une release publiée depuis plus de trois jours sans son fichier est signalée par une issue.

`apres` (facultatif, tous types) est une commande lancée une fois la version écrite. Elle reçoit
EPINGLAGE_SOURCE, EPINGLAGE_ANCIENNE, EPINGLAGE_VERSION, EPINGLAGE_FICHIER (l'archive téléchargée)
et EPINGLAGE_NOTE (un fichier : son texte va dans la PR).
"""

import base64
import hashlib
import json
import os
import re
import subprocess
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

VERSION = re.compile(r"^v?\d+(\.\d+)+$|^\d{4}-\d{2}-\d{2}\.\d+$")
LISIBLE = re.compile(r"[\w.+-]{1,60}")
DELAI_ARCHIVE = timedelta(days=3)


class Echec(Exception):
    """La source ne peut pas être lue ou écrite ; les autres continuent."""


def cle(version):
    return tuple(int(n) for n in re.findall(r"\d+", version))


def lancer(commande, *, env=None, dossier=None, reprises=0, attente=10):
    for essai in range(reprises + 1):
        res = subprocess.run(
            commande, shell=isinstance(commande, str), executable="/bin/bash" if isinstance(commande, str) else None,
            cwd=dossier, env={**os.environ, **(env or {})}, capture_output=True, text=True, check=False,
        )
        if res.returncode == 0:
            return res.stdout
        if essai < reprises:
            time.sleep(attente * 2**essai)
    nom = commande if isinstance(commande, str) else " ".join(commande)
    raise Echec(f"{nom} (code {res.returncode})\n{(res.stderr or res.stdout)[-1500:]}")


def valider(version, quoi):
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise Echec(f"{quoi} : version « {version} » invalide")
    return version


class Source:
    def __init__(self, nom, conf, racine, temporaire):
        self.nom, self.conf = nom, conf
        self.racine, self.temporaire = Path(racine), Path(temporaire) / nom
        self.ancienne = self.nouvelle = ""
        self.fichier = self.incomplete = ""

    @property
    def lien(self):
        return ""

    def en_retard(self):
        """Lit les versions ; vrai si une plus récente est publiée et complète."""
        self.lire()
        return bool(self.nouvelle) and self.nouvelle != self.ancienne and (
            not self.ancienne or cle(self.nouvelle) > cle(self.ancienne)
        )

    @property
    def complete(self):
        """La dernière version est connue : si elle n'est pas en retard, la source est à jour."""
        return bool(self.nouvelle)

    def appliquer(self):
        """Écrit la nouvelle version ; rend la note à mettre dans la PR."""
        self.temporaire.mkdir(parents=True, exist_ok=True)
        note = self.temporaire / "note.md"
        note.write_text("")
        self.env = {"EPINGLAGE_SOURCE": self.nom, "EPINGLAGE_ANCIENNE": self.ancienne,
                    "EPINGLAGE_VERSION": self.nouvelle, "EPINGLAGE_NOTE": str(note)}
        self.ecrire()
        if "apres" in self.conf:
            lancer(self.conf["apres"], dossier=self.racine,
                   env={**self.env, "EPINGLAGE_FICHIER": str(self.fichier)})
        return note.read_text().strip()


class Release(Source):
    @property
    def lien(self):
        return f"https://github.com/{self.conf['depot']}/releases/tag/{self.prefixe}{self.nouvelle}"

    @property
    def prefixe(self):
        return self.conf.get("prefixe", "")

    def lire(self):
        pin = self.racine / self.conf["fichier"]
        self.cle_version = self.conf.get("cle", "version")
        self.ancienne = valider(json.loads(pin.read_text())[self.cle_version], pin.name)
        depot = self.conf["depot"]
        if self.prefixe:
            # Le dépôt publie plusieurs séries : la plus haute version de celle-ci.
            liste = json.loads(lancer(["gh", "api", f"repos/{depot}/releases?per_page=100"], reprises=3))
        else:
            liste = [json.loads(lancer(["gh", "api", f"repos/{depot}/releases/latest"], reprises=3))]
        complete, incompletes = [], []
        for r in liste:
            version = r["tag_name"].removeprefix(self.prefixe)
            if r["draft"] or r["prerelease"] or not r["tag_name"].startswith(self.prefixe):
                continue
            if not VERSION.fullmatch(version):
                continue
            noms = {a["name"]: a for a in r["assets"]}
            attendus = [a.replace("{version}", version) for a in self.conf.get("exige", [])]
            if self.conf.get("archive"):
                attendus.append(self.conf["archive"].replace("{version}", version))
            if all(any(re.fullmatch(a.replace(".", r"\.").replace("*", ".*"), n) for n in noms) for a in attendus):
                complete.append((cle(version), version, noms))
            else:
                incompletes.append((cle(version), version, r["published_at"]))
        # La plus ancienne release incomplète depuis la dernière complète.
        for c, version, date in sorted(incompletes):
            if c > max((x[0] for x in complete), default=cle(self.ancienne)):
                if datetime.now(UTC) - datetime.fromisoformat(date) > DELAI_ARCHIVE:
                    self.incomplete = version
                break
        if not complete:
            self.nouvelle = ""  # Release pas encore complète : au passage suivant.
            return
        _, self.nouvelle, self.jointes = max(complete, key=lambda c: c[0])
        temoin = self.conf.get("identique_si")
        if temoin and cle(self.nouvelle) > cle(self.ancienne):
            # Beaucoup de releases ne changent pas l'archive : même témoin, rien à épingler.
            lus = [zipfile.ZipFile(self.telecharger(v)).read(temoin) for v in (self.ancienne, self.nouvelle)]
            if lus[0] == lus[1]:
                self.nouvelle = self.ancienne

    def telecharger(self, version):
        self.temporaire.mkdir(parents=True, exist_ok=True)
        nom = self.conf["archive"].replace("{version}", version)
        fichier = self.temporaire / nom
        if not fichier.exists():
            lancer(["gh", "release", "download", self.prefixe + version, "-R", self.conf["depot"],
                    "-p", nom, "-O", str(fichier)], reprises=3)
        return fichier

    def ecrire(self):
        pin = self.racine / self.conf["fichier"]
        contenu = json.loads(pin.read_text())
        contenu[self.cle_version] = self.nouvelle
        if self.conf.get("archive"):
            self.fichier = self.telecharger(self.nouvelle)
            nom = self.fichier.name
            sha = hashlib.sha256(self.fichier.read_bytes()).hexdigest()
            publiee = self.jointes[nom].get("digest") or ""
            if publiee != f"sha256:{sha}":
                raise Echec(f"{nom} : sha256 {sha} différent de l'empreinte publiée « {publiee} »")
            contenu["sha256"] = sha
        pin.write_text(json.dumps(contenu, indent=2, ensure_ascii=False) + "\n")


class Npm(Source):
    """Des paquets d'un même dépôt, montés ensemble : l'un peut avoir besoin de l'autre."""

    @property
    def dossier(self):
        return self.racine / self.conf.get("dossier", ".")

    def lire(self):
        deps = json.loads((self.dossier / "package.json").read_text())["dependencies"]
        self.montees = {}
        for paquet in self.conf["paquets"]:
            actuelle = valider(deps.get(paquet), f"package.json, {paquet}")
            derniere = lancer(["npm", "view", f"{paquet}@latest", "version"], reprises=3).strip()
            if re.fullmatch(r"\d+\.\d+\.\d+", derniere) and cle(derniere) > cle(actuelle):
                self.montees[paquet] = (actuelle, derniere)
        self.ancienne, self.nouvelle = (
            ", ".join(f"{p.split('/')[-1]} {v[i]}" for p, v in self.montees.items()) for i in (0, 1))

    complete = True

    def en_retard(self):
        self.lire()
        return bool(self.montees)

    def verifier_provenance(self, paquet, version):
        brut = lancer(["npm", "view", f"{paquet}@{version}", "dist.attestations", "--json"], reprises=3)
        url = (json.loads(brut or "null") or {}).get("url", "")
        if not url.startswith("https://registry.npmjs.org/"):
            raise Echec(f"{paquet} {version} : pas d'attestation de provenance")
        attestations = json.loads(lancer(
            ["curl", "-fsSL", "--retry", "4", "--retry-all-errors", url]))["attestations"]
        for a in attestations:
            if a.get("predicateType") != "https://slsa.dev/provenance/v1":
                continue
            charge = json.loads(base64.b64decode(a["bundle"]["dsseEnvelope"]["payload"]))
            w = charge["predicate"]["buildDefinition"]["externalParameters"]["workflow"]
            if (w["repository"], w["path"]) == (
                f"https://github.com/{self.conf['depot']}", self.conf["workflow"]):
                return
        raise Echec(f"{paquet} {version} : provenance inattendue")

    def ecrire(self):
        for paquet, (_, version) in self.montees.items():
            self.verifier_provenance(paquet, version)
        lancer(["npm", "install", "--save-exact", "--ignore-scripts",
                *(f"{p}@{v[1]}" for p, v in self.montees.items())], dossier=self.dossier, reprises=2)
        lancer(["npm", "audit", "signatures"], dossier=self.dossier, reprises=2)
        deps = json.loads((self.dossier / "package.json").read_text())["dependencies"]
        for paquet, (_, version) in self.montees.items():
            if deps[paquet] != version:
                raise Echec(f"package.json épingle {paquet} {deps[paquet]} au lieu de {version}")


class Commande(Source):
    @property
    def lien(self):
        return self.conf.get("lien", "").replace("{version}", self.nouvelle)

    def lire(self):
        lu = json.loads(lancer(self.conf["verifier"], dossier=self.racine, reprises=2) or "{}")
        self.ancienne, self.nouvelle = lu.get("ancienne", ""), lu.get("nouvelle", "")
        for v in filter(None, (self.ancienne, self.nouvelle)):
            if not isinstance(v, str) or not LISIBLE.fullmatch(v):
                raise Echec(f"{self.conf['verifier']} : version « {str(v)[:200]} » illisible")

    def en_retard(self):
        self.lire()
        return bool(self.nouvelle) and self.nouvelle != self.ancienne

    def ecrire(self):
        lancer(self.conf["appliquer"], dossier=self.racine, reprises=1, env=self.env)


TYPES = {"release": Release, "npm": Npm, "commande": Commande}


def charger(conf, racine, temporaire):
    return [TYPES[c["type"]](nom, c, racine, temporaire) for nom, c in conf["sources"].items()]
