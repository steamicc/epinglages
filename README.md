# Épinglages

Action GitHub qui tient à jour les versions épinglées des dépôts STeaMi : une seule PR par dépôt,
fusionnée seule quand la CI est verte, sans suivi humain.

## Ce qu'elle fait à chaque passage

1. Elle lit la dernière version de chaque source de `.github/epinglages.json`.
2. Sans PR ouverte, elle met tout ce qui est en retard dans une PR, branche `chore/epinglages`.
3. CI en cours : elle attend. Les versions parues entre-temps partent dans la PR suivante.
4. CI verte : GitHub fusionne.
5. CI rouge : elle refait la PR avec la moitié des versions, jusqu'à isoler celle qui casse. Seule
   et rouge deux fois, puis encore après une relance réussie de la CI de `main`, cette version est
   bloquée par une issue `epinglage-bloque`. Les autres passent.

Une panne n'accuse aucune version. Si `main` est rouge aussi, l'action essaie toutes les versions
ensemble (l'une peut le réparer), puis relance la CI de `main`. Une CI annulée ou jamais lancée est
refaite. Une panne qui dure ouvre une issue, fermée seule quand la CI répond.

Une version bloquée pendant que d'autres étaient en retard est réessayée une fois, quand elles ont
toutes avancé : elle pouvait avoir besoin de l'une d'elles.

Une release publiée depuis plus de trois jours sans son fichier ouvre aussi une issue.

Rien n'est mémorisé hors de la PR et des issues : un passage manqué ou répété est sans effet.

## Débloquer une version

L'issue donne la version en cause. Corriger le dépôt, puis fermer l'issue (ou écrire `Closes #n`
dans la PR de correction) : la même version est réessayée. Une version plus récente est essayée
sans attendre, et l'issue se ferme seule quand la source est à jour.

## Garder la main

- Reprendre la PR : l'étiquette `garder-ouverte`, un commit ajouté ou le brouillon. L'action retire
  la fusion automatique et n'y touche plus.
- Refuser des versions : fermer la PR. Une issue s'ouvre pour chacune ; fermer celles des versions à
  reprendre quand même. Les versions suivantes sont proposées normalement.

## Installer

- Un workflow, sur le modèle de `epinglages.yml` dans
  [wiki_steami](https://github.com/steamicc/wiki_steami/tree/main/.github/workflows) : un job
  `preparer`, un job `publier`.
- `.github/epinglages.json` : `titre` (avec `{resume}`), `checks` exigés (`{"nom": "workflow.yml"}`),
  `sources`. Facultatifs : `preparation`, commande lancée avant d'écrire, par exemple `npm ci` ;
  `langue` des PR et des issues (`fr` ou `en`) ; `signature`, pour une ligne `Signed-off-by` ;
  `identite` (`nom`, `courriel`) des commits, si le dépôt en impose une.
- Un ruleset qui exige ces checks sans que la GitHub App puisse le contourner : sinon l'action
  refuse d'activer la fusion automatique.

| Type | Champs |
| --- | --- |
| `release` | `depot`, `fichier` ; facultatifs : `archive`, `cle` (défaut `version`), `prefixe` du tag, `exige` (fichiers joints attendus), `identique_si` (fichier de l'archive qui dit si elle a changé) |
| `npm` | `depot`, `workflow` (provenance exigée), `paquets` (montés ensemble) ; facultatif : `dossier` du `package.json` (défaut : la racine) |
| `commande` | `verifier` (écrit `{"ancienne": …, "nouvelle": …}`), `appliquer` ; facultatif : `lien` |

`apres`, pour tous les types, est une commande lancée une fois la version écrite. Un code de sortie
non nul laisse la source à son ancienne version et ouvre une issue.

## Sécurité

`preparer` télécharge des fichiers et lance des commandes, avec un jeton en lecture seule. `publier`
tourne sur une autre machine, avec le jeton de l'App : il ne reçoit qu'un correctif, refait lui-même
le commit sur `main`, refuse toute modification de `.github/` et n'exécute rien de téléchargé. Le
reste du correctif est jugé par la CI, comme toute PR. Les archives sont comparées à l'empreinte
publiée par GitHub, et les paquets npm à leur provenance.

## Essayer

```bash
python3 -m unittest
```

`preparer` seul affiche la décision sans rien écrire sur GitHub.
