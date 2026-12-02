"""The watch page: torrents matched by the `action: watch` rules, grouped by rule."""

import time
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from seedkit import engine, i18n, rulesfile
from seedkit.analytics import Catalog
from seedkit.config import Settings
from seedkit.db import KeyValue, Snapshot, Torrent
from seedkit.rules import HnrResult
from seedkit.ruleset import Rule

CACHE_SECONDS = 300


@dataclass
class WatchItem:
    torrent: Torrent
    tracker: str  # display name
    hnr: HnrResult
    reasons: list[str]


@dataclass
class WatchGroup:
    rule: Rule
    index: int  # position in the `rules:` list
    items: list[WatchItem]

    @property
    def critical(self) -> bool:
        return self.rule.level == "critical"


@dataclass
class WatchView:
    groups: list[WatchGroup] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len({i.torrent.hash for g in self.groups for i in g.items})

    def items(self) -> list[tuple[WatchItem, WatchGroup]]:
        """Each torrent once, under the first group listing it."""
        seen, result = set(), []
        for g in self.groups:
            for i in g.items:
                if i.torrent.hash not in seen:
                    seen.add(i.torrent.hash)
                    result.append((i, g))
        return result


_cache: dict[tuple, WatchView] = {}


def _cache_key(session: Session, settings: Settings) -> tuple:
    p = rulesfile.path(settings)
    return (
        str(settings.seedkit_db),
        i18n.get_lang(),
        p.stat().st_mtime_ns if p.exists() else None,
        session.scalar(select(func.max(Snapshot.ts))),
        session.get(KeyValue, rulesfile.MIGRATED_KEY) is not None,
        int(time.time()) // CACHE_SECONDS,
    )


def evaluate(session: Session, settings: Settings, now: int | None = None, fresh: bool = False) -> WatchView:
    """Watch groups: enabled watch rules with at least one match, critical first, then in file order.

    Without `now`, the result is cached for a few minutes (keyed on the rules file and the last collection) so the
    navigation badge stays cheap; `fresh=True` recomputes it (the watch page itself).
    """
    global _cache
    key = _cache_key(session, settings) if now is None else None
    if key is not None and not fresh and (cached := _cache.get(key)) is not None:
        return cached
    view = _evaluate(session, settings, now or int(time.time()))
    if key is not None:
        _cache = {key: view}  # replaced in one step: concurrent requests never see a half-cleared cache
    return view


def _evaluate(session: Session, settings: Settings, now: int) -> WatchView:
    ruleset, errors = rulesfile.effective(settings, session)
    if ruleset is None:
        return WatchView(errors=errors)
    evaluation = engine.evaluate(session, ruleset, now=now)
    catalog = Catalog.load(session)
    index = {r.name: i for i, r in enumerate(ruleset.rules)}
    groups = [
        WatchGroup(
            result.rule,
            index[result.rule.name],
            [WatchItem(m.torrent, m.tracker, catalog.hnr(m.torrent, now), m.reasons) for m in result.matches],
        )
        for result in evaluation.watch
        if result.rule.enabled and result.matches
    ]
    groups.sort(key=lambda g: (not g.critical, g.index))
    return WatchView(groups, errors)
