# seedkit

Boîte à outils pour seedbox qBittorrent, orientée trackers privés. Outil autonome : il ne parle qu'à l'API Web
de qBittorrent (URL + clé d'API ou identifiants), sans dépendance à Prowlarr ou à une stack *arr.

## Commandes

```sh
uv run pytest                                  # tests
uv run ruff check . && uv run ruff format .    # lint + format (lignes de 120)
uv run seedkit check | serve | collect | tui | backup DIR
```

## Architecture (`src/seedkit/`)

- `config.py` : réglages pydantic-settings (`QBIT_*`, `SEEDKIT_*`, `SMB_*`), dont les verrous d'écriture.
- `qbit.py` : wrapper `qbittorrent-api` → dataclasses `TorrentData`. Tracker principal = premier tracker *working*,
  identifié par son nom d'hôte. Détection « unregistered » par regex sur le message du tracker.
- `db.py` : SQLAlchemy/SQLite. `Torrent` (état courant, `removed_at` quand il disparaît de qBit), `Snapshot`
  (compteurs cumulés), `TrackerAlias` (domaine → nom), `TrackerRule` (règles H&R par nom), `ActionLog`, `KeyValue`.
  Pas de migrations : on ne fait qu'ajouter des tables (`create_all`).
- `collector.py` : upsert des torrents + un snapshot par torrent et par collecte.
- `rules.py` : statut et progression H&R.
- `analytics.py` : `Catalog` (alias + règles), upload par fenêtre (deltas entre snapshots), efficacité, classements,
  stats par tracker, liste « à surveiller ».
- `trackers.py` : renommer / fusionner / séparer les trackers, règles, export/import YAML, suggestions de fusion.
- `cleanup.py` : suppression avec la porte de sécurité `eligible()` et la garde cross-seed (données partagées
  jamais supprimées).
- Moteur de règles : `ruleset.py` (format YAML, validation, messages d'erreur localisés ; effet `action:
  watch | propose | auto`), `engine.py` (évaluation + explications ; les règles `watch` vont dans
  `Evaluation.watch`, sans garde-fous, et n'alimentent jamais les candidats), `duplicates.py` (unités par `content_path`, groupes same_files /
  same_title / episode_in_pack), `releases.py` (analyse des noms de release), `autoclean.py` (règles `auto`,
  délai de grâce, table `AutoPending`), `rulesfile.py` (fichier `data/rules.yaml`, ex-`cleanup-rules.yaml` renommé au premier accès, modèles FR/EN, règles
  `watch` par défaut et migration unique des anciens fichiers), `rulesedit.py` (modifier une règle dans le YAML),
  `rulesform.py` (formulaire ↔ règle), `rulesdoc.py` (fiche de chaque champ et clé → `/rules/schema.json`),
  `ruleslint.py` (erreurs du validateur + avertissements, avec ligne/colonne → `/rules/lint`).
- `watch.py` : page « À surveiller » = résultat des règles `watch` (cache court pour le badge de navigation).
- `actions.py` : reannounce, recheck, tags (verrou `SEEDKIT_ALLOW_ACTIONS`).
- `retention.py`, `notify.py` (ntfy/Discord), `smb.py` (orphelins/manquants, lecture seule), `backup.py`.
- `service.py` : tâches de fond (collecte, alertes, résumé, tags, compactage, scan SMB).
- `views.py` : données des pages et de l'API (palette par tracker stable).
- `web/` : FastAPI + Jinja + HTMX + Chart.js, assets embarqués dans `web/static` (pas de CDN, pas de build).
  Éditeur YAML : `web/static/rules-editor.js` (module ES) sur CodeMirror 6, embarqué en modules ES dans
  `web/static/vendor/codemirror6` et résolu par une import map (`web/codemirror.py`, versions figées ; mise à jour
  avec `scripts/vendor_codemirror.py`). `tests/test_editor_js.py` vérifie le module avec Node s'il est installé.
  `web/api.py` : API JSON en lecture seule, consommée par la TUI.
- `tui.py` : TUI Textual, client de l'API JSON.
- `i18n.py` / `i18n_en.py` : traduction FR → EN US. Le texte français sert de clé : `_("…")` dans les templates
  (Markup, arguments échappés), `tr("…")` en Python (toujours importé `t as tr` pour éviter qu'une variable
  locale `t` ne masque la fonction). Tout nouveau texte doit être ajouté à `EN` (test de complétude).

## Principes à respecter

- qBittorrent ne donne que des compteurs cumulés : toute stat « sur une période » passe par les snapshots.
- **Efficacité** = Go uploadés / Go occupés / jour : c'est la métrique des classements, pas le ratio brut.
- Un tracker **sans règle est intouchable** : jamais proposé à la suppression.
- Toute écriture vers qBittorrent est verrouillée par défaut ; une suppression passe par un **aperçu puis une
  confirmation**, et `cleanup.delete` revérifie chaque torrent. Le module SMB ne supprime jamais rien.
- Une règle de nettoyage ne contourne jamais les garde-fous : sans règle H&R, H&R non rempli ou protégé = jamais
  sélectionné. Dans le doute (ex. qualité inconnue), le moteur garde le torrent.
- Les tests ne doivent jamais écrire dans `data/` : la fixture `settings` pointe la base et le fichier de règles
  vers `tmp_path`.
- Les écritures se testent avec `tests/fakes.FakeClient`, jamais contre une vraie seedbox.
- Graphiques : la couleur suit le tracker (`views.Palette`), palette validée (dataviz) dans `seedkit.css`.
- L'interface est en français et en anglais US, le code et les commentaires en anglais.
- Repo public (`XNinety9/Seedkit`, MIT) : aucune donnée personnelle (vrais noms de trackers, contenus) dans le code,
  les tests ou la doc ; utiliser des exemples génériques (`acme.org`).
- CI : `.github/workflows/ci.yml` (lint, tests, build Docker) ; CD : `release.yml` (image GHCR multi-arch,
  release GitHub sur tag `v*`).
