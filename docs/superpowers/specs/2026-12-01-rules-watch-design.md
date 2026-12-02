# Règles unifiées : surveillance, nettoyage et page de gestion

## Intention

Aujourd'hui, la page « À surveiller » applique des critères codés en dur (`analytics.problem`). Les règles de
nettoyage, elles, vivent dans un fichier YAML qu'on n'édite qu'en texte brut. L'utilisateur veut deux choses :

1. pouvoir définir **ses propres critères de surveillance** (ex. `ratio < 0.1`) et voir leurs résultats sur la
   page « À surveiller », un groupe par règle ;
2. avoir une **page dédiée aux règles** pour les gérer (liste, création, modification), sans écrire de YAML.

Ce qui en fait un succès : on observe d'abord ce qu'une règle attrape, puis on la fait passer en
« proposer à la suppression » quand on lui fait confiance, et tout ça depuis la même page.

## Objectifs

- Une seule liste de règles. Chaque règle a un **effet** : `watch` (surveiller), `propose` (proposer à la
  suppression) ou `auto` (supprimer automatiquement après le délai de grâce).
- La page « À surveiller » affiche le résultat des règles `watch`. Les critères actuels deviennent des règles
  par défaut, modifiables et désactivables.
- Une page « Règles » : liste, activation, ordre, création, édition par formulaire avec aperçu en direct,
  suppression. Le YAML reste disponible en mode avancé.
- Après la mise à jour, la page « À surveiller » montre la même chose qu'avant, sans rien faire.

## Hors sujet

- Les règles H&R par tracker (page Trackers) ne changent pas.
- Pas de nouveau stockage : le fichier `cleanup-rules.yaml` reste la source de vérité.
- Pas d'onglet Règles dans la TUI (la TUI affiche seulement la nouvelle watchlist).

## Anti-objectifs

- Une règle `watch` ne doit **jamais** pouvoir supprimer quoi que ce soit, ni alimenter le nettoyage.
- Passer une règle en `propose` ou `auto` ne contourne aucun garde-fou : `eligible()`, les protections, la
  revérification dans `cleanup.delete` et le verrou `SEEDKIT_ALLOW_DELETE` restent tels quels.
- La watchlist ne doit pas se retrouver vide, ou sans ses alertes, à cause de la mise à jour.

## Approches considérées

- **A. Une liste unique, un effet par règle** (choisie par l'utilisateur). Une règle passe de « surveiller » à
  « proposer » sans être réécrite. Il n'y a qu'une page et qu'un format.
- **B. Deux listes séparées** (`watch:` et `rules:`). C'est plus cloisonné, mais il y a deux endroits à gérer
  et on ne peut pas promouvoir une règle.
- Édition : on garde le **YAML comme stockage**, et le formulaire génère le YAML. L'autre option, stocker les
  règles en base avec un export YAML, aurait cassé l'édition à la main et la sauvegarde par simple copie du
  dossier `data/`.

## Conception

### Format du fichier (version 1, compatible)

- Nouvelle clé de règle : `action: watch | propose | auto`, `propose` par défaut. L'ancien `auto: true`
  reste accepté et vaut `action: auto`. Les deux à la fois et contradictoires = erreur de validation.
- Pour `action: watch` :
  - `select`, `grace` et `delete_files` sont refusés (message d'erreur localisé) ;
  - `keep` est accepté avec `duplicate` (on surveille les exemplaires qu'on ne garderait pas) ;
  - nouvelles clés facultatives : `level: warning | critical` (`warning` par défaut, sert à la couleur et au
    tri) et `notify: true | false` (`false` par défaut).
- Nouveaux champs de condition, pour exprimer les critères actuels :
  - `tracker_error: bool` (`tracker_status` dans `TRACKER_ERROR_STATUSES`) ;
  - `complete: bool` (`amount_left == 0`).
- `protect` ne s'applique qu'aux effets `propose` et `auto`. Un torrent protégé reste visible dans la
  watchlist.

### Évaluation (`engine.py`)

- `evaluate()` sépare les règles selon leur effet. Les règles `propose` et `auto` gardent exactement leur
  comportement actuel : protections, `eligible()`, règle « la première qui sélectionne garde le torrent »,
  `select`.
- Les règles `watch` s'évaluent sur **tous** les torrents actifs, sans protections ni `eligible()`, mais avec
  la porte globale (`disk_free`…). Un torrent peut apparaître sous plusieurs règles `watch`.
- `Evaluation` gagne une liste `watch: list[RuleResult]`.

### Règles de surveillance par défaut

Elles reproduisent `analytics.problem` :

| Nom (FR) | Condition | level | notify |
|---|---|---|---|
| H&R en danger | `hnr: at_risk` | critical | true |
| Retirés du tracker | `unregistered: true` | critical | true |
| Erreurs qBittorrent | `state: [error, missingFiles]` | warning | true |
| Tracker en erreur | `tracker_error: true` | warning | true |
| Bloqués sur les métadonnées | `state: metaDL`, `age: "> 1h"` | warning | true |
| Téléchargements morts | `complete: false`, `seeders: 0`, `inactive: "> 7d"` | warning | true |

Elles sont ajoutées aux modèles FR et EN de `rulesfile.py`. Les noms de règle doivent être uniques : la règle de
nettoyage « Retirés du tracker » du modèle devient « Retirés du tracker (suppression) », et la migration la
renomme de la même façon si elle porte encore l'ancien nom. Un torrent en pause n'est signalé que si son H&R
est en danger, comme aujourd'hui.

### Migration

- Fichier absent : le moteur utilise le modèle par défaut en mémoire, sans rien écrire. Les tâches de fond ont
  donc une watchlist et des alertes même si personne n'a encore ouvert l'interface.
- Fichier existant sans aucune règle `watch` et sans le drapeau `KeyValue` `rules.watch_migrated` : les règles
  par défaut sont **ajoutées en tête de `rules:`** au premier chargement par l'interface web, qui connaît la
  langue. Le drapeau est ensuite posé, pour que l'utilisateur puisse les supprimer toutes sans qu'elles
  reviennent. Tant que la migration n'a pas eu lieu, les tâches de fond utilisent ces règles en mémoire.
- La migration passe par `rulesfile.save` (validation + `.bak`).

### Écriture depuis le formulaire

- Module `rulesio` (ou dans `rulesfile.py`) : charger le YAML en liste de dicts, remplacer, ajouter, supprimer
  ou déplacer **une** règle, puis réécrire le tout avec un ordre de clés stable (`name`, `action`, `when`, puis
  les options). Le résultat passe par `parse()` avant écriture.
- Les commentaires écrits à la main sont perdus à la réécriture, sauf l'en-tête du modèle, qui est régénéré.
  Accepté par l'utilisateur.
- Les règles sont identifiées par leur nom (déjà unique). Renommer = modifier le nom dans le formulaire.

### Page « Règles » (`/rules`, nouvelle entrée de navigation)

- Deux sections : **Protections**, puis **Règles** dans l'ordre du fichier.
- Pour chaque règle :
  - son nom ;
  - un badge d'effet (Surveiller / Proposer / Auto, avec Auto en couleur d'avertissement) ;
  - un résumé lisible des conditions (`engine._summary`) ;
  - le nombre de torrents trouvés en ce moment, et pour `propose`/`auto`, le nombre écartés par les
    garde-fous ;
  - un interrupteur activé/désactivé ;
  - des boutons monter/descendre (l'ordre compte pour le nettoyage), modifier et supprimer (avec
    confirmation).
- Boutons « Nouvelle règle » et « Éditer le YAML » (l'éditeur actuel, déplacé en `/rules/yaml`). L'ancienne
  route `/cleanup/rules` redirige vers `/rules/yaml`. Le bouton « Modifier les règles » de `/cleanup` pointe
  vers `/rules`.

### Formulaire d'une règle (`/rules/new`, `/rules/{slug}`)

- Nom, puis effet (boutons radio). Le choix `auto` affiche un rappel : délai de grâce, et rien ne part sans
  `SEEDKIT_ALLOW_DELETE`.
- Conditions : lignes « champ / opérateur / valeur », toutes combinées en ET. Le champ est une liste
  déroulante avec les libellés de `FIELD_LABELS`, et l'opérateur et la saisie s'adaptent au type (nombre,
  taille, durée, liste, booléen, type de doublon, statut H&R). On peut ajouter et retirer des lignes.
- Si la condition contient `any`, `all` ou `not`, le formulaire l'affiche en YAML dans une zone de texte
  propre à cette règle, au lieu des lignes.
- Options selon l'effet : `keep` (avec doublon), `level` et `notify` (watch), `select` / `delete_files` /
  `grace` (propose et auto).
- **Aperçu en direct** (HTMX, comme `/cleanup/rules/check`) : la liste des torrents trouvés, et les torrents
  écartés avec leur raison.
- Enregistrer valide côté serveur et réaffiche le formulaire avec des messages d'erreur par champ.

### Page « À surveiller »

- Un groupe par règle `watch` active qui trouve au moins un torrent, dans l'ordre du fichier, les `critical`
  en premier. Le titre du groupe est le nom de la règle, avec un lien vers son formulaire.
- Le tableau et les boutons reannounce/recheck sont conservés.
- Si aucune règle ne trouve rien : l'état vide actuel, avec un lien vers `/rules`.

### Autres consommateurs de `analytics.watchlist`

Ce sont `views.overview` (compteur), `web/app.py` (badge de navigation), l'API `/api/watch` (TUI),
`notify.check_alerts` et `notify.summary_text`. Tous passent par une fonction unique, par exemple
`watch.evaluate(session, settings)`, qui renvoie les groupes par règle :

- le compteur = le nombre de torrents **distincts** ;
- les alertes ne concernent que les règles `notify: true`, avec la clé `hash|nom de la règle` ;
- l'API garde sa forme actuelle (`reason` = le nom de la règle), pour que la TUI continue de marcher sans
  modification ;
- `analytics.problem` et `analytics.watchlist` sont supprimés (`rules.is_problematic` reste, il sert au H&R).

### Divers

- Les colonnes numériques de la page Torrents ont leur titre aligné à droite (`.table th.num`, déjà fait).
- Tout nouveau texte passe par `_()` / `tr()` et est ajouté à `i18n_en.py`.
- Le README (section Règles de nettoyage) documente `action`, `level`, `notify` et les nouveaux champs.

## Tests

- Parsing : `action`, l'ancien `auto`, les clés refusées pour `watch`, `level` et `notify`, les nouveaux
  champs.
- Moteur : une règle `watch` trouve des torrents sans règle H&R ou protégés, et n'alimente jamais
  `candidates`. Le comportement de `propose` et `auto` ne change pas (tests existants).
- Les règles par défaut reproduisent les cas de `analytics.problem` (même jeu de torrents qu'avant).
- Migration : fichier absent, fichier sans règle `watch`, drapeau déjà posé, et suppression de toutes les
  règles `watch` sans qu'elles reviennent.
- Écriture : aller-retour formulaire → YAML → `parse`, renommage, déplacement, suppression, `.bak`.
- Routes web : `/rules`, création, modification, aperçu, activation, ordre, redirection `/cleanup/rules`.
- Alertes : seulement pour les règles `notify`, et une seule fois par (torrent, règle).
- Tout avec `FakeClient` et `tmp_path`, jamais `data/`.

## Laissé au développeur

L'organisation exacte des modules, le style visuel des lignes de condition (dans le design system existant de
`seedkit.css`), les icônes et le découpage en commits.
