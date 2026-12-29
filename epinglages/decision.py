"""Que faire maintenant ? Fonction pure : aucun réseau, aucun fichier.

Un passage compare l'état voulu (les sources en retard) à l'état réel (la PR ouverte, sa CI, celle
de main, les versions bloquées) et rend une seule action. Rien n'est mémorisé ailleurs que dans la
PR et les issues : un passage manqué ou répété est sans effet.

Une version n'est accusée qu'après deux CI rouges, une CI de main relancée et verte, puis une
troisième CI rouge : sinon la panne peut venir d'ailleurs, ou avoir cessé entre-temps.
"""

from dataclasses import dataclass, field

ESSAIS_MAX = 2
RELANCES_MAX = 3


@dataclass
class PR:
    numero: int
    tete: str
    versions: dict  # source -> version, telles qu'écrites dans la PR
    ci: str  # "attente", "vert", "rouge" ou "annule" (finie sans verdict)
    essais: int = 1
    relances: int = 0  # CI sans verdict, refaites sans compter d'essai
    douteux: bool = False  # main a été vu rouge : le rouge de la PR ne prouve rien
    conflit: bool = False
    humaine: bool = False  # commit humain, brouillon ou étiquette garder-ouverte
    auto: bool = False  # fusion automatique activée par le robot
    perimee: bool = False  # CI jamais finie
    base: str = ""  # commit de main d'où part la PR
    ci_finie: str = ""  # date de fin de la CI (ISO 8601)


@dataclass
class Main:
    """La CI de main au commit d'où part la PR."""

    ci: str = "absent"  # "attente", "vert", "rouge", "annule", ou "absent" : pas de CI sur main
    tentatives: int = 1
    avance: bool = False  # main a reçu d'autres commits depuis
    temoin: bool = False  # CI lancée après l'échec de la PR
    repos: bool = False  # dernière tentative ancienne : on peut relancer encore


@dataclass
class Action:
    genre: str  # "rien", "attendre", "laisser", "fusionner", "proposer", "relancer-main"
    sources: list = field(default_factory=list)
    essais: int = 1
    relances: int = 0
    bloquer: dict = field(default_factory=dict)  # source -> version
    alerte: str = ""  # panne qui n'est due à aucune version
    raison: str = ""


def decider(retard, bloquees, pr=None, main=None):
    """retard : {source: nouvelle version}, dans l'ordre ; bloquees : {source: version}."""
    main = main or Main()
    candidates = [s for s, v in retard.items() if bloquees.get(s) != v]
    if pr is None:
        if not candidates:
            return Action("rien", raison="tout est à jour ou bloqué")
        return Action("proposer", candidates, raison="sources en retard")

    if pr.humaine:
        return Action("laisser" if pr.auto else "attendre", raison=f"PR #{pr.numero} laissée à un humain")

    # Sources de la PR encore utiles ; elles repartent à leur version la plus récente.
    lot = [s for s in pr.versions if s in candidates] or candidates

    def refaire(raison, relances=0, alerte=""):
        """Le même lot, sans l'accuser : le nombre d'essais ne suit que les mêmes versions."""
        memes = {s: retard[s] for s in lot} == pr.versions
        return Action("proposer", lot, pr.essais if memes else 1, relances, alerte=alerte, raison=raison)

    if pr.conflit:
        return refaire("PR en conflit avec main")
    if pr.ci == "vert":
        return Action("fusionner", raison="CI verte")
    if pr.ci == "attente" and not pr.perimee:
        return Action("attendre", raison="CI en cours")
    if pr.ci in ("attente", "annule"):
        # Annulée, ou jamais lancée : aucune version en cause. Trois reprises, puis une par péremption.
        alerte = "sans-verdict" if pr.relances >= RELANCES_MAX else ""
        if alerte and not pr.perimee:
            return Action("attendre", alerte=alerte, raison="CI sans verdict, encore")
        return refaire("CI sans verdict", pr.relances + 1, alerte)

    if main.ci == "attente":
        return Action("attendre", raison="CI de main en cours")
    if main.ci in ("rouge", "annule"):
        if main.avance:
            return refaire("main était rouge, et a changé depuis")
        if candidates and {s: retard[s] for s in candidates} != pr.versions:
            # Une version plus récente peut être celle qui répare main.
            return Action("proposer", candidates, raison="main est rouge : essai de toutes les versions")
        alerte = "main-rouge" if main.tentatives >= RELANCES_MAX else ""
        if alerte and not main.repos:
            return Action("attendre", alerte=alerte, raison="main reste rouge")
        return Action("relancer-main", alerte=alerte, raison="main est rouge aussi : aucune version en cause")
    if pr.douteux:
        return refaire("main était rouge, et ne l'est plus")

    if len(pr.versions) > 1:
        return Action("proposer", lot[: (len(pr.versions) + 1) // 2], raison="CI rouge : moitié du lot")
    source, version = next(iter(pr.versions.items()))
    reste = [s for s in candidates if s != source]
    if retard.get(source) != version:
        # Version plus récente parue, ou source déjà à jour. Les autres d'abord : une source fautive
        # qui publie souvent ne les fait pas attendre.
        return Action("proposer", reste or lot, raison="version de la PR dépassée")
    if pr.essais < ESSAIS_MAX:
        return Action("proposer", [source], pr.essais + 1, raison="CI rouge : nouvel essai")
    if main.ci == "vert" and pr.essais == ESSAIS_MAX:
        if not main.temoin:
            return Action("relancer-main", raison=f"CI de main relancée avant d'accuser {source} {version}")
        return Action("proposer", [source], pr.essais + 1, raison="main est vert : dernier essai")
    return Action("proposer" if reste else "rien", reste, bloquer={source: version},
                  raison=f"{source} {version} casse la CI")
