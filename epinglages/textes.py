"""Ce que le moteur écrit dans les PR et les issues, dans la langue du dépôt."""

FR = {
    "pr": "Versions amont à épingler.",
    "colonnes": "| Source | Avant | Après |",
    "mode": "La PR est fusionnée dès que la CI est verte. Si elle est rouge, le moteur la refait avec moins de "
            "versions, jusqu'à isoler celle qui casse.\n\nPour garder la main : l'étiquette `garder-ouverte`, un "
            "commit ajouté ou le brouillon. Pour refuser ces versions : fermer la PR.",
    "aucune": "aucune",
    "suite": "Les autres versions continuent d'être épinglées, et le dépôt garde l'ancienne version de "
             "celle-ci.\n\nPour débloquer : corriger le dépôt puis fermer cette issue (ou `Closes` dans la PR de "
             "correction), et la même version est réessayée. Une version plus récente est essayée sans attendre. "
             "L'issue se ferme seule quand la source est à jour.",
    "bloque": "Épinglage bloqué : {source} {version}",
    "ci": "La version [{version}]({lien}) de `{source}`, seule dans la PR #{pr}, laisse la CI rouge à chaque "
          "essai, alors que celle de `main` est verte.",
    "refuse": "Épinglage refusé : {source} {version}",
    "refus": "La PR #{pr}, qui épinglait `{source}` {version}, a été fermée sans être fusionnée. Pour reprendre "
             "cette version seulement, fermer cette issue.",
    "ecriture": "La version {version} de `{source}` n'a pas pu être écrite. Le moteur réessaie à chaque passage.",
    "incomplete_titre": "Release incomplète : {source} {version}",
    "incomplete": "La release {version} de `{source}` est publiée depuis plusieurs jours sans le fichier attendu : "
                  "le dépôt garde la dernière version complète. Voir le workflow de release en amont. L'issue se "
                  "ferme seule quand une version complète est épinglée.",
    "alerte": "Épinglages en attente : panne de la CI",
    "main-rouge": "La CI de `main` reste rouge après plusieurs relances. Les épinglages attendent : aucune version "
                  "n'est en cause. Le moteur la relance encore toutes les six heures, et reprend dès que `main` est "
                  "réparé. Si une des versions de la PR le répare mais qu'une autre casse la CI, fermer la PR, puis "
                  "l'issue de la version à reprendre.",
    "sans-verdict": "La CI de la PR d'épinglage a été annulée ou n'est jamais partie, plusieurs fois de suite. "
                    "Aucune version n'est en cause. Le moteur réessaie toutes les trois heures.",
    "repond": "La CI répond de nouveau : issue fermée par le robot.",
    "a_jour": "`{source}` est à jour : issue fermée par le robot.",
    "fermee": "Aucune version de cette PR ne reste à épingler, ou aucune n'a pu être écrite : fermée par le moteur. "
              "Il ouvre une autre PR dès qu'il y a une version à proposer.",
}

EN = {
    "pr": "Upstream versions to pin.",
    "colonnes": "| Source | Before | After |",
    "mode": "This PR merges itself once CI is green. If CI is red, the bot rebuilds it with fewer versions until it "
            "isolates the one that breaks.\n\nTo take over: add the `garder-ouverte` label or a commit, or convert it "
            "to a draft. To reject these versions: close the PR.",
    "aucune": "none",
    "suite": "Other versions keep being pinned, and the repository stays on the previous version of this one."
             "\n\nTo unblock: fix the repository, then close this issue (or use `Closes` in the fixing PR), and the "
             "same version is tried again. A newer version is tried right away. This issue closes itself once the "
             "source is up to date.",
    "bloque": "Pin blocked: {source} {version}",
    "ci": "Version [{version}]({lien}) of `{source}`, alone in PR #{pr}, turns CI red on every attempt while CI is "
          "green on the default branch.",
    "refuse": "Pin rejected: {source} {version}",
    "refus": "PR #{pr}, which pinned `{source}` {version}, was closed without being merged. To accept only this "
             "version again, close this issue.",
    "ecriture": "Version {version} of `{source}` could not be written. The bot tries again on every run.",
    "incomplete_titre": "Incomplete release: {source} {version}",
    "incomplete": "Release {version} of `{source}` was published days ago without the expected file: the repository "
                  "stays on the latest complete version. Check the upstream release workflow. This issue closes "
                  "itself once a complete version is pinned.",
    "alerte": "Version pins on hold: CI outage",
    "main-rouge": "CI stays red on the default branch after several re-runs. Pins are on hold, and no version is to "
                  "blame. The bot still re-runs it every six hours, and resumes once the branch is fixed. If one "
                  "version of the PR fixes it but another one breaks CI, close the PR, then close the issue of the "
                  "version to keep.",
    "sans-verdict": "CI of the pin PR was cancelled or never started, several times in a row. No version is to blame. "
                    "The bot tries again every three hours.",
    "repond": "CI is back: issue closed by the bot.",
    "a_jour": "`{source}` is up to date: issue closed by the bot.",
    "fermee": "No version of this PR is left to pin, or none could be written: closed by the bot. It opens another PR "
              "as soon as there is a version to propose.",
}

LANGUES = {"fr": FR, "en": EN}
