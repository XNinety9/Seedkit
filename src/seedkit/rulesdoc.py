"""Documentation of every rule field and key, for the editor's completion and help panel (/rules/schema.json)."""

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


def _values(name: str, kind: str) -> list[str] | None:
    if name == "hnr":
        return list(HNR_VALUES)
    if kind == "duplicate":
        return list(DUPLICATE_KINDS)
    if kind == "bool":
        return ["true", "false"]
    return None


def schema() -> dict:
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
    }
