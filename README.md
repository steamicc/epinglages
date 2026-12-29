# Épinglages

Action GitHub qui tient à jour les versions épinglées des dépôts STeaMi : une seule PR par dépôt,
fusionnée seule quand la CI est verte, sans suivi humain.

## Ce qu'elle fait à chaque passage

1. Elle lit la dernière version de chaque source de `.github/epinglages.json`.
2. Sans PR ouverte, elle met tout ce qui est en retard dans une PR, branche `chore/epinglages`.
3. CI en cours : elle attend. Les versions parues entre-temps partent dans la PR suivante.
4. CI verte : GitHub fusionne.
5. CI rouge : elle refait la PR avec la moitié des versions, jusqu'à isoler celle qui casse. Seule
   et rouge deux fois de suite, cette version est bloquée par une issue `epinglage-bloque`. Les
   autres passent.

Si `main` est rouge aussi, aucune version n'est bloquée : l'action relance la CI de `main`.

Rien n'est mémorisé hors de la PR et des issues : un passage manqué ou répété est sans effet.

## Débloquer une version

L'issue donne la version en cause. Corriger le dépôt, puis fermer l'issue (ou écrire `Closes #n`
dans la PR de correction) : la même version est réessayée. Une version plus récente est essayée
sans attendre, et l'issue se ferme seule quand la source est à jour.

Pour garder la main sur la PR : l'étiquette `garder-ouverte`, un commit ajouté ou le brouillon
suffisent. L'action n'y touche plus.

## Installer

- Un workflow, sur le modèle de `epinglages.yml` dans
  [wiki_steami](https://github.com/steamicc/wiki_steami/tree/main/.github/workflows).
- `.github/epinglages.json` : `titre` (avec `{resume}`), `checks` exigés, et `sources`.
- Un ruleset qui exige ces checks sans que la GitHub App puisse le contourner : sinon l'action
  refuse d'activer la fusion automatique.

| Type | Champs |
| --- | --- |
| `release` | `depot`, `fichier` ; facultatifs : `archive`, `cle` (défaut `version`), `prefixe` du tag, `exige` (fichiers joints attendus), `identique_si` (fichier de l'archive qui dit si elle a changé) |
| `npm` | `depot`, `workflow` (provenance exigée), `paquets` (montés ensemble) |
| `commande` | `verifier` (écrit `{"ancienne": …, "nouvelle": …}`), `appliquer` ; facultatif : `lien` |

`apres`, pour tous les types, est une commande lancée une fois la version écrite. Un code de sortie
non nul laisse la source à son ancienne version et ouvre une issue.

## Sécurité

`preparer` télécharge des fichiers et lance des commandes avec un jeton en lecture seule. Le jeton
de l'App n'est créé qu'ensuite, pour `publier`, qui n'exécute rien de téléchargé et n'écrit jamais ce
jeton dans `.git/config`. Les archives sont comparées à l'empreinte publiée par GitHub.

## Essayer

```bash
python3 -m unittest
```

L'entrée `essai: "true"` affiche la décision sans rien écrire sur GitHub.
