"""The cleanup rules file: loading, default template, validated saving."""

import logging
import shutil
import time
from dataclasses import replace
from pathlib import Path

import yaml
from sqlalchemy.orm import Session

from seedkit.config import Settings
from seedkit.db import KeyValue
from seedkit.i18n import get_lang
from seedkit.ruleset import Rule, RuleSet, RuleSetError, parse

WATCH_FR = """\
  - name: H&R en danger
    action: watch
    level: critical
    notify: true
    when: { hnr: at_risk }

  - name: Retirés du tracker
    action: watch
    level: critical
    notify: true
    when: { unregistered: true }

  - name: Erreurs qBittorrent
    action: watch
    notify: true
    when: { state: [error, missingFiles] }

  - name: Tracker en erreur
    action: watch
    notify: true
    when: { tracker_error: true, unregistered: false }

  - name: Bloqués sur les métadonnées
    action: watch
    notify: true
    when: { state: metaDL, age: "> 1h" }

  - name: Téléchargements morts
    action: watch
    notify: true
    when: { complete: false, seeders: 0, inactive: "> 7d", not: { state: [pausedDL, stoppedDL] } }
"""

WATCH_EN = """\
  - name: H&R at risk
    action: watch
    level: critical
    notify: true
    when: { hnr: at_risk }

  - name: Removed from the tracker
    action: watch
    level: critical
    notify: true
    when: { unregistered: true }

  - name: qBittorrent errors
    action: watch
    notify: true
    when: { state: [error, missingFiles] }

  - name: Tracker errors
    action: watch
    notify: true
    when: { tracker_error: true, unregistered: false }

  - name: Stuck on metadata
    action: watch
    notify: true
    when: { state: metaDL, age: "> 1h" }

  - name: Dead downloads
    action: watch
    notify: true
    when: { complete: false, seeders: 0, inactive: "> 7d", not: { state: [pausedDL, stoppedDL] } }
"""

HEADER_FR = """\
# Règles seedkit — documentation : https://github.com/XNinety9/Seedkit#règles-de-nettoyage
#
# Chaque règle a un effet (« action ») :
#   watch   : le torrent apparaît dans « À surveiller » ; rien n'est jamais supprimé ;
#   propose : (par défaut) le torrent est PROPOSÉ dans l'écran Nettoyage ;
#   auto    : suppression automatique après « grace » (3 jours par défaut), uniquement si SEEDKIT_ALLOW_DELETE=true.
# Pour propose et auto, un torrent dont le tracker n'a pas de règle H&R, ou dont le H&R n'est pas rempli,
# n'est jamais touché.
"""

HEADER_EN = """\
# seedkit rules — documentation: https://github.com/XNinety9/Seedkit#règles-de-nettoyage
#
# Each rule has an effect ("action"):
#   watch   : the torrent is listed on the Watch page; nothing is ever deleted;
#   propose : (default) the torrent is PROPOSED on the Cleanup screen;
#   auto    : deleted automatically after "grace" (3 days by default), only when SEEDKIT_ALLOW_DELETE=true.
# For propose and auto, a torrent whose tracker has no H&R rule, or whose H&R is not met yet,
# is never touched.
"""

TEMPLATE_FR = (
    HEADER_FR
    + """\
version: 1

# Les protections passent avant tout (elles ne cachent rien dans « À surveiller »).
protect:
  - name: Tag « keep »
    when: { tag: keep }

rules:
"""
    + WATCH_FR
    + """
  - name: Retirés du tracker (suppression)
    when: { unregistered: true }

  - name: Épisodes couverts par un pack
    when: { duplicate: episode_in_pack }

  - name: Mêmes fichiers en double
    when: { duplicate: same_files }
    keep: best_ratio

  - name: Même titre, on garde la meilleure qualité
    when: { duplicate: same_title }
    keep: highest_quality

  - name: Dormants
    when:
      seed_time: ">= 60d"
      upload_30d: "< 100 MiB"
      seeders: ">= 3"

  - name: Disque presque plein
    when: { disk_free: "< 100 GiB" }
    select: { order_by: efficiency_30d, until_free: 200 GiB }
"""
)

TEMPLATE_EN = (
    HEADER_EN
    + """\
version: 1

# Protections always win (they hide nothing from the Watch page).
protect:
  - name: Keep tag
    when: { tag: keep }

rules:
"""
    + WATCH_EN
    + """
  - name: Removed from the tracker (delete)
    when: { unregistered: true }

  - name: Episodes covered by a season pack
    when: { duplicate: episode_in_pack }

  - name: Same files twice
    when: { duplicate: same_files }
    keep: best_ratio

  - name: Same title, keep the best quality
    when: { duplicate: same_title }
    keep: highest_quality

  - name: Dormant
    when:
      seed_time: ">= 60d"
      upload_30d: "< 100 MiB"
      seeders: ">= 3"

  - name: Disk almost full
    when: { disk_free: "< 100 GiB" }
    select: { order_by: efficiency_30d, until_free: 200 GiB }
"""
)

# Old propose-rule names that the default watch rules now use: renamed on migration.
RENAMED = {
    "Retirés du tracker": "Retirés du tracker (suppression)",
    "Removed from the tracker": "Removed from the tracker (delete)",
}
MIGRATED_KEY = "rules.watch_migrated"
log = logging.getLogger(__name__)


def template(lang: str) -> str:
    return TEMPLATE_FR if lang == "fr" else TEMPLATE_EN


def default_watch(lang: str) -> tuple[Rule, ...]:
    return parse("rules:\n" + (WATCH_FR if lang == "fr" else WATCH_EN)).rules


LEGACY_NAME = "cleanup-rules.yaml"  # the file's name before it held watch rules too
SUFFIXES = ("", ".bak", ".pre-watch")


def path(settings: Settings) -> Path:
    """The rules file. A path to the former `cleanup-rules.yaml` means `rules.yaml` in the same directory, and an
    existing `cleanup-rules.yaml` (with its backups) is renamed once, unless `rules.yaml` already exists."""
    p = settings.seedkit_rules
    if p.name == LEGACY_NAME:
        p = p.with_name("rules.yaml")
    legacy = p.with_name(LEGACY_NAME)
    if not p.exists() and legacy.is_file():
        try:
            for suffix in SUFFIXES:
                old = legacy.with_name(LEGACY_NAME + suffix)
                new = p.with_name(p.name + suffix)
                if old.exists() and not new.exists():
                    old.rename(new)
            log.info("Renamed %s to %s", legacy, p)
        except OSError as exc:  # read-only directory: keep using the old file
            log.warning("Could not rename %s to %s: %s", legacy, p, exc)
            return legacy
    return p


def read(settings: Settings) -> str:
    p = path(settings)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(template(get_lang()), encoding="utf-8")
    return p.read_text(encoding="utf-8")


def load(settings: Settings, create: bool = True) -> tuple[str, RuleSet | None, list[tuple[str, str]]]:
    """(text, ruleset or None, errors). With create=False a missing file means "the default rules", and nothing is
    written (background jobs must not create the file: only the UI knows the user's language)."""
    if not create and not path(settings).exists():
        return "", parse(template(get_lang())), []
    text = read(settings)
    try:
        return text, parse(text), []
    except RuleSetError as exc:
        return text, None, exc.errors


def save(settings: Settings, text: str) -> RuleSet:
    """Validate then write; the previous version is kept next to it as .bak. Raises RuleSetError."""
    ruleset = parse(text)
    p = path(settings)
    if p.exists():
        shutil.copyfile(p, p.with_suffix(p.suffix + ".bak"))
    p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return ruleset


def _migrated(session: Session) -> bool:
    return session.get(KeyValue, MIGRATED_KEY) is not None


def _mark_migrated(session: Session) -> None:
    session.merge(KeyValue(key=MIGRATED_KEY, value="true", ts=int(time.time())))
    session.commit()


def effective(settings: Settings, session: Session) -> tuple[RuleSet | None, list[tuple[str, str]]]:
    """The rules in force, never writing: a file written before watch rules existed gets the default watch rules
    in memory until the UI migrates it."""
    _, ruleset, errors = load(settings, create=False)
    if ruleset is None or not path(settings).exists() or any(r.watch for r in ruleset.rules) or _migrated(session):
        return ruleset, errors
    defaults = default_watch(get_lang())
    names = {r.name for r in defaults}
    rules = tuple(replace(r, name=_new_name(r.name)) if r.name in names else r for r in ruleset.rules)
    return RuleSet(ruleset.version, ruleset.protect, defaults + rules), errors


def _new_name(name: str) -> str:
    return RENAMED.get(name, name + " (2)")


def migrate(settings: Settings, session: Session) -> bool:
    """Add the default watch rules to a rules file that has none, once. Returns True when the file was rewritten."""
    if _migrated(session) or not path(settings).exists():
        return False
    text, ruleset, _ = load(settings, create=False)
    if ruleset is None:
        return False
    if any(r.watch for r in ruleset.rules):
        _mark_migrated(session)
        return False
    from seedkit import rulesedit  # rulesedit imports this module

    lang = get_lang()
    defaults = yaml.safe_load(WATCH_FR if lang == "fr" else WATCH_EN)
    names = {d["name"] for d in defaults}
    for i, rule in enumerate(rulesedit.rules_of(text, "rules")):
        if rule.get("name") in names:
            text = rulesedit.upsert(text, "rules", rule | {"name": _new_name(rule["name"])}, i, rule["name"], lang)
    text = rulesedit.prepend(text, defaults, lang)
    try:
        original = path(settings)
        keep = original.with_suffix(original.suffix + ".pre-watch")
        if not keep.exists():  # the file as written by hand, kept for good (.bak only keeps the last version)
            shutil.copyfile(original, keep)
        save(settings, text)
    except (RuleSetError, OSError) as exc:
        log.warning("Could not add the default watch rules to %s: %s", path(settings), exc)
        return False
    _mark_migrated(session)
    return True
