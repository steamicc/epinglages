"""Que faire maintenant ? Fonction pure : aucun réseau, aucun fichier.

Un passage compare l'état voulu (les sources en retard) à l'état réel (la PR ouverte, sa CI, celle
de main, les versions bloquées) et rend une seule action. Rien n'est mémorisé ailleurs que dans la
PR et les issues : un passage manqué ou répété est sans effet.
"""

from dataclasses import dataclass, field

ESSAIS_MAX = 2


@dataclass
class PR:
    numero: int
    tete: str
    versions: dict  # source -> version, telles qu'écrites dans la PR
    ci: str  # "attente", "vert" ou "rouge"
    essais: int = 1
    conflit: bool = False
    humaine: bool = False  # commit humain, brouillon ou étiquette garder-ouverte
    perimee: bool = False  # CI jamais finie


@dataclass
class Action:
    genre: str  # "rien", "attendre", "fusionner", "proposer", "relancer-main"
    sources: list = field(default_factory=list)
    essais: int = 1
    bloquer: dict = field(default_factory=dict)  # source -> version
    raison: str = ""


def decider(retard, bloquees, pr=None, main_rouge=False):
    """retard : {source: nouvelle version}, dans l'ordre ; bloquees : {source: version}."""
    candidates = [s for s, v in retard.items() if bloquees.get(s) != v]
    if pr is None:
        if not candidates:
            return Action("rien", raison="tout est à jour ou bloqué")
        return Action("proposer", candidates, raison="sources en retard")

    if pr.humaine:
        return Action("attendre", raison=f"PR #{pr.numero} laissée à un humain")

    # Sources de la PR encore utiles ; elles repartent à leur version la plus récente.
    lot = [s for s in pr.versions if s in candidates] or candidates
    if pr.conflit:
        return Action("proposer", lot, pr.essais, raison="PR en conflit avec main")
    if pr.ci == "vert":
        return Action("fusionner", raison="CI verte")
    if pr.ci == "attente" and not pr.perimee:
        return Action("attendre", raison="CI en cours")

    if pr.ci == "rouge" and main_rouge:
        return Action("relancer-main", raison="main est rouge aussi : aucune version en cause")
    if len(pr.versions) > 1:
        moitie = lot[: (len(pr.versions) + 1) // 2]
        return Action("proposer", moitie, raison="CI rouge : moitié du lot")
    source, version = next(iter(pr.versions.items()))
    if retard.get(source) != version:
        # Version plus récente parue, ou source déjà à jour.
        return Action("proposer", lot, raison="version de la PR dépassée")
    if pr.essais < ESSAIS_MAX:
        return Action("proposer", [source], pr.essais + 1, raison="CI rouge : nouvel essai")
    reste = [s for s in candidates if s != source]
    return Action("proposer" if reste else "rien", reste, bloquer={source: version},
                  raison=f"{source} {version} casse la CI")
