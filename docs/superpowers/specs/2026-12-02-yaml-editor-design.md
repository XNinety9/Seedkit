# Éditeur YAML des règles

## Intention

La zone « condition en YAML » du formulaire de règle est invisible : `.code-editor` a été dessinée pour l'éditeur
pleine page (pas de bordure, même fond que la carte). Au-delà de ce défaut, l'utilisateur veut un vrai éditeur
pour écrire des règles sans aller chercher la doc ailleurs :

- coloration syntaxique et numéros de ligne ;
- validation par le schéma des règles, avec un linter qui signale les erreurs **sur la bonne ligne** ;
- surtout, une aide à proximité : **complétion pendant la frappe**, plus un **panneau qui explique** le champ sous
  le curseur (choix de l'utilisateur : les deux).

## Objectifs

- Un seul composant d'éditeur, utilisé à deux endroits : la condition YAML du formulaire (`/rules/new`,
  `/rules/{section}/{index}`) et la page du fichier complet (`/rules/yaml`).
- Erreurs et avertissements affichés dans la marge et soulignés, avec leur message au survol et dans une liste
  sous l'éditeur. Un clic sur un message place le curseur sur la ligne.
- Complétion selon le contexte, et une fiche par champ (type, opérateurs, valeurs, exemple, explication).
- Rendu soigné dans le style de seedkit, en thème clair et sombre, en FR et en EN.

## Hors sujet

- Les lignes champ / opérateur / valeur du formulaire ne changent pas.
- Pas de nouveau format de règle : le validateur actuel (`ruleset.parse`) reste l'unique schéma.
- Pas de conversion automatique lignes → YAML (mineur connu, reste ouvert).

## Anti-objectifs

- Pas de CDN, pas d'étape de build, pas de chaîne d'outils JS (règle du projet).
- Sans JavaScript, la page doit rester utilisable : l'éditeur remplace une `<textarea>` qui reste la source du
  formulaire.
- La validation affichée ne doit jamais diverger de celle de l'enregistrement : même code côté serveur.

## Approches considérées

1. **CodeMirror 6 via une import map** (choisie). Les modules ES de CodeMirror 6 sont copiés tels quels dans
   `web/static/vendor/codemirror6/`, et une `<script type="importmap">` fait correspondre leurs noms
   (`@codemirror/state`…) aux fichiers. Pas de build ni de CDN. Il lit vraiment le YAML (arbre syntaxique Lezer),
   ce qui donne un contexte de curseur fiable, et la complétion montre une fiche à côté de chaque suggestion. Il
   est activement maintenu. Coût : 17 paquets, environ 1,2 Mo non minifiés (environ 300 Ko compressés), et un
   navigateur de 2023 ou plus récent (import maps).
2. CodeMirror 5, fichiers UMD : plus simple à embarquer, mais il faut deviner le contexte par l'indentation, et
   c'est une génération en maintenance. Écarté après discussion.
3. Éditeur maison (textarea + calque coloré) : fragile, et beaucoup plus de travail. Écarté.

## Conception

### Fichiers embarqués

- Le script `scripts/vendor_codemirror.py` (Python, bibliothèque standard seulement) télécharge les tarballs
  **aux versions figées** depuis `registry.npmjs.org`, vérifie leur `integrity` (sha512 du registre), et copie
  pour chaque paquet son point d'entrée ESM et sa `LICENSE` sous `web/static/vendor/codemirror6/<paquet>/`. Il
  écrit `versions.json`. Toutes les versions doivent dater de plus de deux semaines.
- Paquets :
  - `@codemirror/` : `state`, `view`, `language`, `commands`, `autocomplete`, `lint`, `search`, `lang-yaml`,
    `streamparser` ;
  - `@lezer/` : `common`, `highlight`, `lr`, `yaml` ;
  - `@marijn/find-cluster-break`, `style-mod`, `crelt`, `w3c-keyname`.
- Les fichiers copiés sont committés : le serveur ne télécharge jamais rien. Le script ne sert qu'à mettre à
  jour.
- La macro Jinja `editor_assets()` émet l'import map, puis `<script type="module" src="/static/rules-editor.js">`.
  Elle n'est incluse que sur les pages qui ont un éditeur.
- Le serveur active `GZipMiddleware` (FastAPI) pour les réponses de plus de 1 Ko.

### Schéma (serveur)

`GET /rules/schema.json` (langue de la requête) renvoie :

- `fields` : pour chaque champ de `ruleset.FIELDS` :
  - `kind` ;
  - `label` (`engine.FIELD_LABELS`) ;
  - `help`, une phrase d'explication **nouvelle**, en FR avec traduction EN ;
  - `example`, une valeur prête à insérer (`"< 0.1"`, `"> 7d"`, `at_risk`…) ;
  - `operators` (`rulesform.operators`) ;
  - `values` pour les énumérations (`hnr`, `duplicate`, booléens) ;
  - `global` : vrai pour `disk_free` et `torrent_count`.
- `combinators` : `any`, `all`, `not`, avec une explication.
- `rule_keys` (`name`, `action`, `enabled`, `when`, `level`, `notify`, `keep`, `select`, `delete_files`,
  `grace`) et `protect_keys`, chacun avec une explication, ses valeurs (`action`, `level`, `keep`) et les effets
  où il est permis.
- `select_keys` (`order_by`, `until_free`, `limit`).
- `top_keys` (`version`, `protect`, `rules`).

Les explications vivent dans un module `rulesdoc.py` (texte FR source, `tr()`, EN dans `i18n_en.py`). Un test
vérifie que chaque champ et chaque clé du validateur a sa fiche.

### Validation et linter (serveur)

`POST /rules/lint` (form : `text`, `scope` = `file` | `condition`) renvoie
`{"diagnostics": [{"line", "col", "end_line", "end_col", "severity": "error" | "warning", "message"}], "ok": bool}`.
Les lignes et colonnes commencent à 0, comme CodeMirror.

- Pour `scope=condition`, le texte est la valeur de `when`. Il est validé comme
  `{"rules": [{"name": "_", "when": <texte>}]}`, et les chemins sont ramenés au texte d'origine.
- Les erreurs viennent de `ruleset.parse` (`RuleSetError` : chemin + message). Le chemin (`rules[2].when.ratio`)
  est converti en position grâce à l'arbre de nœuds de `yaml.compose`. On prend le nœud de la **clé** pour un
  champ inconnu, et le nœud de la **valeur** sinon. Si on ne trouve pas, on remonte au parent le plus proche.
- Une erreur de syntaxe YAML prend la position de `problem_mark`.
- Avertissements propres au linter. Le validateur les ignore et ils ne bloquent jamais l'enregistrement :
  - **clé en double** dans un même dictionnaire (YAML garde silencieusement la dernière) ;
  - champ inconnu : suggestion « tu voulais dire `ratio` ? » (`difflib.get_close_matches`), ajoutée au message
    d'erreur existant ;
  - `when` vide ou absent sur une règle `propose` / `auto` : « cette règle vise tous les torrents » ;
  - tabulation dans l'indentation.
- L'enregistrement (`/rules/yaml`, formulaire) ne change pas : il refuse sur erreur, jamais sur avertissement.

### Éditeur (client)

Le module `web/static/rules-editor.js` (sans build, sans dépendance autre que CodeMirror) expose
`SeedkitEditor.attach(textarea, {scope, schemaUrl, lintUrl, helpPanel})` :

- **Affichage** : un `EditorView` est inséré juste avant la `textarea`, qui est ensuite cachée mais reste la
  source envoyée avec le formulaire. L'éditeur a :
  - les numéros de ligne, une marge d'erreurs et la ligne active ;
  - la coloration via `@codemirror/lang-yaml` ;
  - le repli et la mise en évidence des crochets ;
  - l'annulation (historique) ;
  - la recherche (`@codemirror/search`, Ctrl-F) ;
  - Tab qui insère deux espaces (`indentWithTab`).
- **Thème** : les classes `.cm-*` sont stylées dans `seedkit.css` (surface, marge, sélection, menus) et un
  `HighlightStyle` donne aux jetons des classes CSS (`tok-*`) colorées dans `seedkit.css`, uniquement à partir des variables existantes, donc correct en
  clair et en sombre :
  - fond `--surface-2` et bordure visible (cela corrige l'éditeur invisible) ;
  - clés en `--text`, chaînes en `--good-text` ;
  - nombres, tailles et durées en `--series-1` ;
  - opérateurs `< > ..` mis en relief ;
  - commentaires en `--muted` ;
  - erreurs soulignées en `--status-critical`, avertissements en `--status-warning`.

  Hauteur : le contenu, entre 8 lignes (condition) ou 24 lignes (fichier) et 70vh, avec défilement au-delà.
- **Lint** : la source `linter()` de `@codemirror/lint` appelle `lintUrl` (délai de 400 ms). Les diagnostics sont
  affichés dans la marge, soulignés, et en infobulle et dans une liste sous l'éditeur (« 2 erreurs ·
  1 avertissement »), qui place le curseur au clic. Les réponses arrivées en retard sont ignorées (numéro de
  requête).
- **Contexte du curseur** : il est lu dans l'arbre syntaxique YAML (`syntaxTree` : nœuds `Pair`, `Key`,
  `BlockMapping`, `BlockSequence`, et leurs équivalents en style « flow »). En remontant les parents depuis le
  curseur, on sait où on se trouve :
  - en position de clé dans `when` (ou dans un `any` / `all` / `not`), dans une règle, dans `select` ou à la
    racine ;
  - ou en position de valeur, et de quelle clé.

  En mode `condition`, la racine est déjà `when`. La validation reste au serveur.
- **Complétion** (`@codemirror/autocomplete`), automatique pendant la frappe et à la demande avec Ctrl-Espace. Chaque
  suggestion a une fiche (`info`) affichée à côté du menu : explication, type, exemple. Elle propose :
  - clé dans `when` → les champs (libellé et type en grisé), puis `any` / `all` / `not`. Choisir `ratio` insère
    `ratio: "< 0.1"` avec la valeur sélectionnée, prête à être retapée ;
  - valeur d'un champ énuméré → ses valeurs (`at_risk`, `pending`…, `same_title`…, `true` / `false`) ;
  - valeur d'un champ numérique → les opérateurs suivis de l'exemple (`"< 0.1"`, `">= 0.1"`, `"0.1..1"`) ;
  - clé de règle → les clés permises qui manquent encore, filtrées selon `action` ;
  - valeur de `action`, `level`, `keep`, `order_by` → leurs valeurs.
- **Panneau d'aide** (`helpPanel`) :
  - en haut, la **fiche du contexte courant** (champ ou clé sous le curseur) : libellé, explication, type,
    opérateurs, valeurs permises et un exemple avec un bouton « Insérer » ;
  - en dessous, la **liste cherchable** de tous les champs, groupés (texte, tailles, durées, nombres, spéciaux,
    globaux). Un clic sur un champ insère `champ: exemple` à la position de clé la plus proche ;
  - le panneau se met à jour quand le curseur bouge (léger délai). Sans contexte reconnu, il montre la structure
    d'une règle.
- **Raccourcis** : Ctrl-Espace (complétion), Ctrl-F (recherche intégrée), Ctrl-S (enregistrer le formulaire),
  Échap (fermer la complétion). Ils sont rappelés en une ligne sous
  l'éditeur.

### Intégration

- **`/rules/yaml`** :
  - à gauche, l'éditeur (scope `file`) ;
  - à droite, le panneau d'aide, qui remplace l'« Aide-mémoire » statique, puis l'aperçu existant
    (`rules_check`) ;
  - l'aperçu htmx reste branché sur la `textarea` : l'éditeur la met à jour et déclenche `input` à chaque
    modification.
- **Formulaire de règle** :
  - la boîte « condition en YAML » utilise l'éditeur (scope `condition`) ;
  - son panneau d'aide s'affiche sous l'éditeur, dans la même carte, replié sur la fiche courante, avec un lien
    « tous les champs » pour déplier la liste. La colonne de droite est déjà occupée par l'aperçu des torrents ;
  - le passage lignes → YAML rafraîchit l'éditeur (`refresh()` quand il devient visible).
- Si CodeMirror ne charge pas (navigateur sans import maps, erreur réseau), la `textarea` reste visible, avec un style lisible (bordure + fond `--surface-2`).

### Tests

- `rulesdoc` : chaque champ de `FIELDS`, chaque clé autorisée par `ruleset` et chaque combinateur a une fiche
  (help, example), en FR et en EN (`test_i18n`).
- `/rules/schema.json` : forme attendue, et les opérateurs proposés sont ceux que `rulesform.operators` accepte.
- `/rules/lint` :
  - champ inconnu → erreur sur la ligne et la colonne de la clé, avec suggestion ;
  - mauvaise valeur → position de la valeur ;
  - YAML invalide → position de `problem_mark` ;
  - clé en double → avertissement ;
  - `when` vide sur une règle `propose` → avertissement ;
  - `scope=condition` → positions relatives au texte de la condition ;
  - texte valide → `ok` à vrai, sans diagnostic.
- Les avertissements ne bloquent pas l'enregistrement (`/rules/yaml` accepte un fichier avec clé en double).
- Les pages `/rules/yaml` et `/rules/new` incluent l'import map. La page `/` ne l'inclut pas. Chaque fichier
  référencé dans l'import map existe sous `web/static`.
- `scripts/vendor_codemirror.py` : un test hors réseau vérifie que la liste des paquets du script correspond aux
  entrées de l'import map.
- Le JavaScript n'a pas de tests automatiques (le projet n'en a pas). Vérification manuelle : complétion,
  marques d'erreur, panneau, thèmes, EN.

## Laissé au développeur

Le découpage exact de `rules-editor.js`, le détail visuel du panneau et des menus (dans le système existant de
`seedkit.css`), les icônes et le découpage en commits.
