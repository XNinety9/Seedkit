"""Documentation of every rule field and key, for the editor's completion and help panel (/rules/schema.json)."""

import yaml

from seedkit import rulesform
from seedkit.engine import FIELD_LABELS
from seedkit.i18n import t as tr
from seedkit.ruleset import ACTIONS, DUPLICATE_KINDS, FIELDS, GLOBAL_FIELDS, HNR_VALUES, KEEP_STRATEGIES, LEVELS

# field → (help, example as YAML text)
FIELD_HELP = {
    "tracker": ("Nom du tracker (alias défini dans Trackers & règles). Une liste vaut « l'un de ».", "Acme"),
    "category": ("Catégorie qBittorrent du torrent.", "films"),
    "tag": ("Vrai si le torrent porte au moins un de ces tags qBittorrent.", "keep"),
    "name": ("Nom du torrent : contient ce texte, ou expression régulière si elle commence par « ~ ».", '"~ 1080p"'),
    "state": ("État qBittorrent (uploading, stalledUP, pausedUP, error, metaDL…).", "stalledUP"),
    "hnr": ("Statut Hit & Run calculé par seedkit pour le torrent.", "at_risk"),
    "unregistered": ("Le tracker ne connaît plus le torrent (retiré ou supprimé).", "true"),
    "tracker_error": ("Le tracker principal répond en erreur ou est injoignable.", "true"),
    "complete": ("Le téléchargement est terminé (plus rien à récupérer).", "false"),
    "duplicate": (
        "Le torrent est un exemplaire en trop d'un doublon ; « keep » choisit celui qu'on garde.",
        "same_title",
    ),
    "size": ("Taille totale du torrent.", '"> 50 GiB"'),
    "uploaded": ("Upload total depuis l'ajout du torrent.", '"< 1 GiB"'),
    "upload_24h": ("Upload des dernières 24 heures.", '"< 100 MiB"'),
    "upload_7d": ("Upload des 7 derniers jours.", '"< 500 MiB"'),
    "upload_30d": ("Upload des 30 derniers jours.", '"< 1 GiB"'),
    "ratio": ("Ratio upload / téléchargement du torrent.", '"< 0.1"'),
    "efficiency_24h": ("Efficacité sur 24 h : Go uploadés par Go occupé et par jour.", '"< 0.01"'),
    "efficiency_7d": ("Efficacité sur 7 jours : Go uploadés par Go occupé et par jour.", '"< 0.01"'),
    "efficiency_30d": ("Efficacité sur 30 jours : Go uploadés par Go occupé et par jour.", '"< 0.01"'),
    "efficiency_all": ("Efficacité depuis l'ajout : Go uploadés par Go occupé et par jour.", '"< 0.01"'),
    "seed_time": ("Temps passé à seeder.", '">= 45d"'),
    "age": ("Temps écoulé depuis l'ajout du torrent.", '"> 90d"'),
    "inactive": ("Temps écoulé depuis la dernière activité (upload ou download).", '"> 7d"'),
    "seeders": ("Nombre de seeders sur le tracker.", '">= 3"'),
    "leechers": ("Nombre de leechers sur le tracker.", '"== 0"'),
    "disk_free": (
        "Espace libre sur le disque de la seedbox. Condition globale : elle active ou non toute la règle.",
        '"< 100 GiB"',
    ),
    "torrent_count": (
        "Nombre total de torrents actifs. Condition globale : elle active ou non toute la règle.",
        '"> 500"',
    ),
}

KEY_HELP = {
    "name": "Nom de la règle, unique dans le fichier.",
    "when": "Les conditions : toutes doivent être vraies.",
    "enabled": "false désactive la règle sans la supprimer.",
    "action": "Effet : watch (surveiller), propose (proposer à la suppression, par défaut) ou auto (supprimer "
    "automatiquement après le délai de grâce).",
    "level": "Pour watch : warning ou critical (mis en avant dans « À surveiller »).",
    "notify": "Pour watch : true envoie une alerte quand un torrent entre dans la règle.",
    "keep": "Pour les doublons : quel exemplaire garder.",
    "select": "Pour propose et auto : trier les candidats et n'en garder qu'une partie.",
    "delete_files": "Pour propose et auto : false retire le torrent sans effacer ses fichiers.",
    "grace": "Pour auto : durée pendant laquelle le torrent doit correspondre avant d'être supprimé.",
    "auto": "Ancienne forme de « action: auto ».",
    "order_by": "Champ numérique de tri ; un « - » devant trie du plus grand au plus petit.",
    "until_free": "S'arrêter dès que cette quantité d'espace libre serait atteinte.",
    "limit": "Nombre maximum de torrents retenus.",
    "version": "Version du format : 1.",
    "protect": "Protections : un torrent protégé n'est jamais proposé à la suppression.",
    "rules": "Les règles, dans l'ordre : pour le nettoyage, la première qui retient un torrent le garde.",
}

COMBINATOR_HELP = {
    "any": "Au moins une des conditions de la liste est vraie.",
    "all": "Toutes les conditions de la liste sont vraies.",
    "not": "La condition qui suit est fausse.",
}

RULE_KEYS = ("name", "action", "enabled", "when", "level", "notify", "keep", "select", "delete_files", "grace")
PROTECT_KEYS = ("name", "enabled", "when")
SELECT_KEYS = ("order_by", "until_free", "limit")
TOP_KEYS = ("version", "protect", "rules")
KEY_ACTIONS = {
    "select": ["propose", "auto"],
    "delete_files": ["propose", "auto"],
    "grace": ["auto"],
    "level": ["watch"],
    "notify": ["watch"],
}
KEY_VALUES = {"action": list(ACTIONS), "level": list(LEVELS), "keep": list(KEEP_STRATEGIES)}


# (group, title, help, rule): the title is also the rule's name; everything is in French and translated by tr().
EXAMPLES = [
    ("simple", "Ratio très bas", "Surveiller les torrents qui seedent depuis un mois sans presque rien uploader.",
     {"action": "watch", "when": {"ratio": "< 0.1", "seed_time": ">= 30d"}}),
    ("simple", "Dormants", "Proposer les torrents anciens qui n'uploadent presque plus.",
     {"when": {"seed_time": ">= 60d", "upload_30d": "< 100 MiB"}}),
    ("simple", "Retirés du tracker", "Proposer les torrents que le tracker ne connaît plus.",
     {"when": {"unregistered": True}}),
    ("advanced", "Gros et inutiles",
     "Gros torrents peu efficaces, très partagés ou anciens, sauf ceux tagués keep : combine any et not.",
     {"when": {"size": "> 20 GiB", "efficiency_30d": "< 0.01",
               "any": [{"seeders": ">= 10"}, {"age": "> 180d"}], "not": {"tag": "keep"}}}),
    ("advanced", "Doublons, meilleure qualité",
     "Le même titre en plusieurs versions : proposer les moins bonnes, garder la meilleure qualité.",
     {"when": {"duplicate": "same_title"}, "keep": "highest_quality"}),
    ("advanced", "Disque presque plein",
     "Sous 50 GiB libres, supprimer automatiquement les moins efficaces jusqu'à 150 GiB libres, après 2 jours.",
     {"action": "auto", "grace": "2d", "when": {"disk_free": "< 50 GiB"},
      "select": {"order_by": "efficiency_30d", "until_free": "150 GiB"}}),
    ("advanced", "H&R en danger chez Acme", "Alerte critique quand un torrent d'Acme risque un Hit & Run.",
     {"action": "watch", "level": "critical", "notify": True, "when": {"tracker": "Acme", "hnr": "at_risk"}}),
]  # fmt: skip


def _dump(data) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def examples() -> list[dict]:
    """Examples for the editor: `rule` is a YAML list item for the file, `when` the condition alone."""
    result = []
    for group, title, help_text, rule in EXAMPLES:
        name = tr(title)
        result.append(
            {
                "group": group,
                "title": name,
                "help": tr(help_text),
                "rule": _dump([{"name": name, **rule}]),
                "when": _dump(rule["when"]),
            }
        )
    return result


def _values(name: str, kind: str) -> list[str] | None:
    if name == "hnr":
        return list(HNR_VALUES)
    if kind == "duplicate":
        return list(DUPLICATE_KINDS)
    if kind == "bool":
        return ["true", "false"]
    return None


def schema(trackers: list[str] | None = None) -> dict:
    """The editor's schema; `trackers` are the known tracker names, offered as values of the `tracker` field."""
    return {
        "fields": {
            name: {
                "kind": kind,
                "label": tr(FIELD_LABELS[name]),
                "help": tr(FIELD_HELP[name][0]),
                "example": FIELD_HELP[name][1],
                "operators": list(rulesform.operators(kind)),
                "values": _values(name, kind),
                "global": name in GLOBAL_FIELDS,
                "suggestions": trackers if name == "tracker" else None,
            }
            for name, kind in FIELDS.items()
        },
        "combinators": {k: tr(v) for k, v in COMBINATOR_HELP.items()},
        "rule_keys": {
            k: {"help": tr(KEY_HELP[k]), "values": KEY_VALUES.get(k), "actions": KEY_ACTIONS.get(k, list(ACTIONS))}
            for k in RULE_KEYS
        },
        "protect_keys": list(PROTECT_KEYS),
        "select_keys": {k: tr(KEY_HELP[k]) for k in SELECT_KEYS},
        "top_keys": {k: tr(KEY_HELP[k]) for k in TOP_KEYS},
        "examples": examples(),
    }
