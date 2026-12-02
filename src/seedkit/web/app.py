import logging
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import yaml
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from seedkit import (
    actions,
    analytics,
    autoclean,
    cleanup,
    engine,
    i18n,
    rulesdoc,
    rulesedit,
    rulesfile,
    rulesform,
    ruleslint,
    trackers,
    views,
)
from seedkit import ruleset as ruleset_mod
from seedkit import watch as watching
from seedkit.config import Settings, get_settings
from seedkit.db import Torrent, make_engine, make_sessionmaker
from seedkit.i18n import t as tr
from seedkit.rules import HNR_LABELS, HnrStatus
from seedkit.ruleset import RuleSetError
from seedkit.ruleset import parse as parse_rules
from seedkit.service import Service, last_smb_scan
from seedkit.web import api, codemirror
from seedkit.web.format import FILTERS

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters.update(FILTERS)
templates.env.globals.update(
    _=i18n.markup,
    tr=i18n.t,
    LANGS=i18n.LANGS,
    HnrStatus=HnrStatus,
    HNR_LABELS=HNR_LABELS,
    WINDOWS=list(analytics.WINDOWS),
    rule_summary=engine.summary,
    IMPORT_MAP=codemirror.import_map(),
    STATUS_COLORS={
        "safe": "var(--status-good)",
        "pending": "var(--status-warning)",
        "at_risk": "var(--status-critical)",
        "no_rule": "var(--status-neutral)",
        "downloading": "var(--series-1)",
    },
)
templates.env.filters["ucfirst"] = lambda s: s[:1].upper() + s[1:] if s else s
templates.env.filters["combine_spark"] = lambda data, color: {**data, "color": color}
templates.env.filters["merge"] = lambda params, **kw: {
    k: v for k, v in ({**params, **kw}).items() if v not in ("", None)
}


def _back(request: Request, fallback: str = "/", **toast) -> RedirectResponse:
    url = request.headers.get("referer") or fallback
    url = url.split("?toast=")[0].split("&toast=")[0]
    if toast:
        url += ("&" if "?" in url else "?") + urlencode(toast)
    return RedirectResponse(url, status_code=303)


def _float(value: str | None) -> float | None:
    if value is None or not str(value).strip():
        return None
    try:
        return float(str(value).replace(",", "."))
    except ValueError as exc:
        raise HTTPException(400, tr("Nombre invalide : {value}", value=repr(value))) from exc


def js_strings() -> dict:
    """Strings and number formats used by seedkit.js."""
    return {
        "locale": "fr-FR" if i18n.get_lang() == "fr" else "en-US",
        "units": ["o", "Ko", "Mo", "Go", "To", "Po"]
        if i18n.get_lang() == "fr"
        else ["B", "KiB", "MiB", "GiB", "TiB", "PiB"],
        "total": tr("Total : {value}"),
        "size": tr("Taille"),
        "upload_per_day": tr("Upload par jour ({window})"),
        "per_day": tr("/jour"),
        "le1": tr("≤ 1 Mo"),
        "torrents": tr("{n} torrents"),
        "upload": tr("Upload : {value}"),
        "size_value": tr("Taille : {value}"),
        "editor": {key: tr(key) for key in EDITOR_STRINGS} | {f"kind:{k}": tr(v) for k, v in EDITOR_KINDS.items()},
    }


# Strings of rules-editor.js (French source → current language).
EDITOR_STRINGS = (
    "Type", "Valeurs", "Exemple", "Opérateurs", "Insérer", "Conditions", "combinaison", "condition globale",
    "{n} erreur(s)", "{n} avertissement(s)", "Aucun problème", "ligne {n}", "Structure d'une règle",
    "Chercher un champ…", "Exemples simples", "Exemples avancés",
    "Texte", "États", "Tailles", "Durées", "Nombres", "Globales",
    "Toutes les conditions doivent être vraies. Tape le début d'un champ ou Ctrl-Espace pour la liste.",
)  # fmt: skip
EDITOR_KINDS = {
    "str": "texte (une valeur ou une liste)",
    "tags": "tags (une valeur ou une liste)",
    "text": "texte ou expression régulière",
    "bool": "oui / non",
    "duplicate": "type de doublon",
    "size": "taille",
    "duration": "durée",
    "float": "nombre",
    "int": "nombre entier",
}


def create_app(settings: Settings | None = None, start_jobs: bool = True, client=None) -> FastAPI:
    settings = settings or get_settings()
    db_engine = make_engine(settings.seedkit_db)
    sessions = make_sessionmaker(db_engine)
    service = Service(settings, sessions, client=client)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        scheduler = None
        if start_jobs:
            scheduler = BackgroundScheduler()
            scheduler.add_job(
                service.collect,
                "interval",
                minutes=settings.seedkit_interval_minutes,
                next_run_time=datetime.now(),
                max_instances=1,
                coalesce=True,
            )
            scheduler.add_job(service.compact, "cron", hour=4, minute=17, max_instances=1, coalesce=True)
            scheduler.start()
        yield
        if scheduler:
            scheduler.shutdown(wait=False)
        db_engine.dispose()

    app = FastAPI(title="seedkit", lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.state.sessions = sessions
    app.state.service = service
    app.state.settings = settings
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    @app.middleware("http")
    async def language(request: Request, call_next):
        lang = i18n.resolve(
            request.query_params.get("lang") or request.cookies.get("seedkit_lang"),
            settings.seedkit_lang,
            request.headers.get("accept-language"),
        )
        i18n.set_lang(lang)
        request.state.lang = lang
        return await call_next(request)

    @app.get("/lang/{code}")
    def set_language(request: Request, code: str):
        if code not in i18n.LANGS:
            raise HTTPException(404)
        response = _back(request)
        response.set_cookie("seedkit_lang", code, max_age=365 * 86400, samesite="lax")
        return response

    app.include_router(api.router)

    def db(request: Request) -> Session:
        return request.app.state.sessions()

    def render(request: Request, name: str, page: str = "", **ctx) -> HTMLResponse:
        with db(request) as session:
            rulesfile.migrate(settings, session)
            watch_count = watching.evaluate(session, settings).count
        return templates.TemplateResponse(
            request,
            name,
            {
                "service": service,
                "settings": settings,
                "page": page,
                "watch_count": watch_count,
                "toast": request.query_params.get("toast"),
                "now": int(time.time()),
                "lang": i18n.get_lang(),
                "js_i18n": js_strings(),
                **ctx,
            },
        )

    def is_htmx(request: Request) -> bool:
        return request.headers.get("HX-Request") == "true"

    # Dashboard -------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request, window: str | None = None):
        if window is not None and window not in analytics.WINDOWS:
            raise HTTPException(400)
        with db(request) as session:
            data = views.dashboard(session, settings, window)
        template = "partials/performance.html" if is_htmx(request) else "dashboard.html"
        return render(request, template, page="dashboard", d=data)

    # Torrents ----------------------------------------------------------------

    @app.get("/torrents", response_class=HTMLResponse)
    def torrents_page(
        request: Request,
        q: str = "",
        tracker: str = "",
        status: str = "",
        sort: str = "added",
        desc: bool = True,
        page: int = 1,
    ):
        with db(request) as session:
            data = views.torrents(session, q, tracker, status, sort, desc, page)
        params = {"q": q, "tracker": tracker, "status": status, "sort": sort, "desc": desc}
        template = "partials/torrents_table.html" if is_htmx(request) else "torrents.html"
        return render(request, template, page="torrents", d=data, params=params)

    # Watch list ----------------------------------------------------------------

    @app.get("/watch", response_class=HTMLResponse)
    def watch(request: Request):
        with db(request) as session:
            view = watching.evaluate(session, settings, fresh=True)
        return render(request, "watch.html", page="watch", view=view)

    @app.post("/watch/action")
    def watch_action(request: Request, action: str = Form(...), hashes: list[str] = Form(...)):
        handler = {"reannounce": actions.reannounce, "recheck": actions.recheck}.get(action)
        if handler is None:
            raise HTTPException(400)
        try:
            with db(request) as session:
                n = handler(service.client, session, settings, hashes)
        except actions.ActionsDisabled as exc:
            return _back(request, "/watch", toast=str(exc))
        return _back(request, "/watch", toast=tr("{n} torrent(s) : {action} envoyé", n=n, action=action))

    # Trackers & rules ------------------------------------------------------------

    @app.get("/trackers", response_class=HTMLResponse)
    def trackers_page(request: Request):
        with db(request) as session:
            catalog = analytics.Catalog.load(session)
            stats = analytics.tracker_stats(session, catalog=catalog)
            palette = views.Palette.build(stats)
            return render(
                request,
                "trackers.html",
                page="trackers",
                stats=stats,
                rules=catalog.rules,
                palette=palette,
                names=[s.name for s in stats],
                orphan_rules=trackers.rules_without_torrents(session),
                suggestions=trackers.suggest_merges(stats, catalog.aliases),
            )

    @app.post("/trackers/rule")
    def save_rule(
        request: Request,
        tracker: str = Form(...),
        min_seed_hours: str = Form(""),
        min_ratio: str = Form(""),
        satisfy: str = Form("any"),
        notes: str = Form(""),
    ):
        try:
            with db(request) as session:
                trackers.set_rule(session, tracker, _float(min_seed_hours), _float(min_ratio), satisfy, notes)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return _back(request, "/trackers", toast=tr("Règle de {tracker} enregistrée", tracker=tracker))

    @app.post("/trackers/rule/delete")
    def delete_rule(request: Request, tracker: str = Form(...)):
        with db(request) as session:
            trackers.delete_rule(session, tracker)
        return _back(request, "/trackers", toast=tr("Règle de {tracker} supprimée", tracker=tracker))

    @app.post("/trackers/rename")
    def rename_tracker(request: Request, tracker: str = Form(...), new_name: str = Form(...)):
        with db(request) as session:
            trackers.rename(session, tracker, new_name)
        return _back(request, "/trackers", toast=f"{tracker} → {new_name.strip()}")

    @app.post("/trackers/merge")
    def merge_tracker(request: Request, tracker: str = Form(...), into: str = Form(...), name: str = Form("")):
        with db(request) as session:
            trackers.merge(session, tracker, into)
            if name.strip():
                trackers.rename(session, into, name)
        target = name.strip() or into
        return _back(request, "/trackers", toast=tr("{tracker} regroupé dans {target}", tracker=tracker, target=target))

    @app.post("/trackers/split")
    def split_tracker(request: Request, tracker: str = Form(...)):
        with db(request) as session:
            trackers.split(session, tracker)
        return _back(request, "/trackers", toast=tr("{tracker} séparé en domaines", tracker=tracker))

    @app.get("/rules.yaml", response_class=PlainTextResponse)
    def export_rules(request: Request):
        with db(request) as session:
            data = trackers.export(session)
        return PlainTextResponse(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
            headers={"Content-Disposition": "attachment; filename=seedkit-rules.yaml"},
        )

    @app.post("/rules/import")
    async def import_rules(request: Request, file: UploadFile):
        try:
            data = yaml.safe_load(await file.read()) or {}
            with db(request) as session:
                n = trackers.import_(session, data)
        except (yaml.YAMLError, ValueError, TypeError) as exc:
            raise HTTPException(400, tr("Fichier de règles invalide : {error}", error=exc)) from exc
        return _back(request, "/trackers", toast=tr("{n} tracker(s) importé(s)", n=n))

    # Cleanup ----------------------------------------------------------------------

    def cleanup_context(session: Session, ruleset) -> dict:
        evaluation = engine.evaluate(session, ruleset)
        total = analytics.overview(session)["size"]
        groups = {
            kind: views.duplicate_groups(evaluation, kind) for kind in ("episode_in_pack", "same_files", "same_title")
        }
        return {
            "ev": evaluation,
            "total": total,
            "pending": autoclean.pending(session, evaluation),
            "groups": groups,
            "no_hnr_rules": not analytics.Catalog.load(session).rules,
        }

    @app.get("/cleanup", response_class=HTMLResponse)
    def cleanup_page(request: Request):
        _, ruleset, errors = rulesfile.load(settings)
        ctx = {"errors": errors, "rules_path": str(rulesfile.path(settings))}
        if ruleset is not None:
            with db(request) as session:
                ctx |= cleanup_context(session, ruleset)
        return render(request, "cleanup.html", page="cleanup", **ctx)

    @app.post("/cleanup/delete")
    def cleanup_delete(request: Request, hashes: list[str] = Form(...)):
        _, ruleset, _ = rulesfile.load(settings)
        if ruleset is None:
            return _back(request, "/cleanup", toast=tr("Le fichier de règles contient des erreurs."))
        deleted = []
        try:
            with db(request) as session:
                # Only current candidates can be deleted, with the options of the rule that selected them.
                by_rule: dict[str, list[str]] = {}
                rules_by_name = {}
                for m in engine.evaluate(session, ruleset).candidates:
                    if m.torrent.hash in hashes:
                        by_rule.setdefault(m.rule.name, []).append(m.torrent.hash)
                        rules_by_name[m.rule.name] = m.rule
                for name, selected in by_rule.items():
                    rule = rules_by_name[name]
                    deleted += cleanup.delete(service.client, session, settings, selected, rule.delete_files, rule=name)
        except cleanup.DeletionDisabled as exc:
            return _back(request, "/cleanup", toast=str(exc))
        freed = FILTERS["size"](sum(t.size for t in deleted))
        return _back(
            request, "/cleanup", toast=tr("{n} torrent(s) supprimé(s), {size} libérés", n=len(deleted), size=freed)
        )

    @app.get("/cleanup/rules")
    def old_rules_editor():
        return RedirectResponse("/rules/yaml", status_code=301)

    # Rules ---------------------------------------------------------------------

    def rule_rows(session: Session, ruleset) -> dict:
        evaluation = engine.evaluate(session, ruleset)
        results = {r.rule.name: r for r in evaluation.results + evaluation.watch}
        protected = [list(evaluation.protected.values()).count(r.name) for r in ruleset.protect]
        return {
            "protect": list(zip(ruleset.protect, protected, strict=True)),
            "rules": [(r, results[r.name]) for r in ruleset.rules],
        }

    @app.get("/rules", response_class=HTMLResponse)
    def rules_page(request: Request):
        with db(request) as session:
            rulesfile.migrate(settings, session)
            _, ruleset, errors = rulesfile.load(settings)
            rows = rule_rows(session, ruleset) if ruleset is not None else None
        return render(request, "rules.html", page="rules", rows=rows, errors=errors)

    def edit_rules(request: Request, change) -> RedirectResponse:
        """Apply `change(text) -> text` to the rules file; refuse when the rule moved or the result is invalid."""
        try:
            rulesfile.save(settings, change(rulesfile.read(settings)))
        except rulesedit.StaleRule:
            return _back(request, "/rules", toast=tr("La règle a changé entre-temps, recharge la page."))
        except (RuleSetError, ValueError):
            return _back(request, "/rules", toast=tr("Le fichier de règles contient des erreurs."))
        return _back(request, "/rules")

    def check_section(section: str) -> None:
        if section not in rulesedit.SECTIONS:
            raise HTTPException(404)

    @app.post("/rules/{section}/{index}/toggle")
    def rule_toggle(request: Request, section: str, index: int, name: str = Form(...)):
        check_section(section)

        def change(text: str) -> str:
            rules = rulesedit.rules_of(text, section)
            enabled = 0 <= index < len(rules) and rules[index].get("enabled", True) is not False
            return rulesedit.set_enabled(text, section, index, not enabled, name)

        return edit_rules(request, change)

    @app.post("/rules/{section}/{index}/delete")
    def rule_delete(request: Request, section: str, index: int, name: str = Form(...)):
        check_section(section)
        return edit_rules(request, lambda text: rulesedit.remove(text, section, index, name))

    @app.post("/rules/rules/{index}/move")
    def rule_move(request: Request, index: int, name: str = Form(...), delta: int = Form(...)):
        return edit_rules(request, lambda text: rulesedit.move(text, index, 1 if delta > 0 else -1, name))

    @app.post("/rules/lint")
    def rules_lint(text: str = Form(""), scope: str = Form("file")):
        diagnostics = ruleslint.lint(text, "condition" if scope == "condition" else "file")
        return JSONResponse(
            {"ok": not any(d.severity == "error" for d in diagnostics), "diagnostics": [asdict(d) for d in diagnostics]}
        )

    @app.get("/rules/schema.json")
    def rules_schema(request: Request):
        with db(request) as session:
            names = known_trackers(session)
        return JSONResponse(rulesdoc.schema(names))

    def known_trackers(session: Session) -> list[str]:
        """Display names of the trackers of active torrents (aliases first), for value suggestions."""
        catalog = analytics.Catalog.load(session)
        return sorted({catalog.name(t.tracker) for t in analytics.active_torrents(session) if t.tracker}, key=str.lower)

    @app.get("/rules/yaml", response_class=HTMLResponse)
    def rules_editor(request: Request):
        text, _, errors = rulesfile.load(settings)
        return render(
            request,
            "rules_editor.html",
            page="rules",
            text=text,
            errors=errors,
            fields=engine.field_reference(),
            rules_path=str(rulesfile.path(settings)),
            rules_name=rulesfile.path(settings).name,
        )

    @app.post("/rules/yaml/check", response_class=HTMLResponse)
    def rules_check(request: Request, text: str = Form("")):
        try:
            ruleset = parse_rules(text)
        except RuleSetError as exc:
            return render(request, "partials/rules_check.html", errors=exc.errors, ev=None)
        with db(request) as session:
            evaluation = engine.evaluate(session, ruleset)
        return render(request, "partials/rules_check.html", errors=[], ev=evaluation)

    @app.post("/rules/yaml")
    def rules_save(request: Request, text: str = Form("")):
        try:
            rulesfile.save(settings, text)
        except RuleSetError as exc:
            return render(
                request,
                "rules_editor.html",
                page="rules",
                text=text,
                errors=exc.errors,
                fields=engine.field_reference(),
                rules_path=str(rulesfile.path(settings)),
                rules_name=rulesfile.path(settings).name,
            )
        return RedirectResponse("/rules?" + urlencode({"toast": tr("Règles enregistrées")}), status_code=303)

    # Rule form -----------------------------------------------------------------

    MANAGED_KEYS = {"name", "action", "auto", "level", "notify", "when", "keep", "select", "delete_files", "grace"}

    def form_page(request: Request, section: str, index: int | None, f: dict, errors, expected: str = ""):
        with db(request) as session:
            trackers_known = known_trackers(session)
        by_key: dict[str, list[str]] = {}
        for where, message in errors:
            by_key.setdefault(where, []).append(message)
        return render(
            request,
            "rule_form.html",
            page="rules",
            section=section,
            index=index,
            expected=expected,
            f=f,
            errors=errors,
            by_key=by_key,
            choices=rulesform_choices(),
            trackers=trackers_known,
        )

    def rulesform_choices() -> dict:
        numeric = [name for name, kind in ruleset_mod.TORRENT_FIELDS.items() if kind in ruleset_mod.NUMERIC_KINDS]
        return {
            "fields": [(name, tr(engine.FIELD_LABELS[name]), kind) for name, kind in ruleset_mod.FIELDS.items()],
            "ops": {kind: rulesform.operators(kind) for kind in set(ruleset_mod.FIELDS.values())},
            "op_labels": {
                ">=": "≥",
                "<=": "≤",
                ">": ">",
                "<": "<",
                "==": "=",
                "!=": "≠",
                "..": tr("entre"),
                "in": tr("est l'un de"),
                "contains": tr("contient"),
                "regex": tr("regex"),
                "is": tr("oui"),
                "is_not": tr("non"),
            },
            "hints": {
                "size": "500 MiB",
                "duration": "45d",
                "float": "0.1",
                "int": "3",
                "str": "Acme, Other",
                "tags": "keep",
                "text": "1080p",
                "hnr": ", ".join(ruleset_mod.HNR_VALUES),
                "duplicate": ", ".join(ruleset_mod.DUPLICATE_KINDS),
                "bool": "",
            },
            "keep": ruleset_mod.KEEP_STRATEGIES,
            "order_by": numeric,
        }

    @app.get("/rules/new", response_class=HTMLResponse)
    def rule_new(request: Request, section: str = "rules"):
        check_section(section)
        f = rulesform.to_form({"action": "watch"}) | {"rows": [rulesform.Row("ratio", "<", "")]}
        return form_page(request, section, None, f, [])

    @app.get("/rules/{section}/{index}", response_class=HTMLResponse)
    def rule_edit(request: Request, section: str, index: int):
        check_section(section)
        try:
            rules = rulesedit.rules_of(rulesfile.read(settings), section)
        except (ValueError, yaml.YAMLError):
            return RedirectResponse("/rules/yaml", status_code=303)
        if not 0 <= index < len(rules) or not isinstance(rules[index], dict):
            raise HTTPException(404)
        return form_page(request, section, index, rulesform.to_form(rules[index]), [], rules[index].get("name", ""))

    async def save_rule_form(request: Request, section: str, index: int | None):
        form = await request.form()
        expected = str(form.get("expected") or "")
        rule, errors = rulesform.from_form(form, section)
        if not errors:
            try:
                text = rulesfile.read(settings)
                if index is not None:
                    current = rulesedit.rules_of(text, section)
                    if 0 <= index < len(current) and isinstance(current[index], dict):
                        rule = {k: v for k, v in current[index].items() if k not in MANAGED_KEYS} | rule
                rulesfile.save(settings, rulesedit.upsert(text, section, rule, index, expected))
            except rulesedit.StaleRule:
                return _back(request, "/rules", toast=tr("La règle a changé entre-temps, recharge la page."))
            except RuleSetError as exc:
                errors = [
                    ("name" if where in ("rules", "protect") else where, message) for where, message in exc.errors
                ]
            except (ValueError, yaml.YAMLError):
                errors = [("", tr("Le fichier de règles contient des erreurs."))]
        if errors:
            return form_page(request, section, index, rulesform.echo(form), errors, expected)
        return RedirectResponse("/rules?" + urlencode({"toast": tr("Règle enregistrée")}), status_code=303)

    @app.post("/rules/new")
    async def rule_create(request: Request):
        section = str((await request.form()).get("section") or "rules")
        check_section(section)
        return await save_rule_form(request, section, None)

    @app.post("/rules/preview", response_class=HTMLResponse)
    async def rule_preview(request: Request):
        form = await request.form()
        section = str(form.get("section") or "rules")
        check_section(section)
        rule, errors = rulesform.from_form(form, section)
        if errors:
            return render(request, "partials/rule_preview.html", errors=errors, result=None)
        parsed = parse_rules(yaml.safe_dump({section: [rule]}, sort_keys=False, allow_unicode=True))
        _, current, _ = rulesfile.load(settings)
        protect = current.protect if current is not None else ()
        if section == "protect":
            ruleset = ruleset_mod.RuleSet(1, parsed.protect, ())
        else:
            ruleset = ruleset_mod.RuleSet(1, protect, parsed.rules)
        with db(request) as session:
            ev = engine.evaluate(session, ruleset)
            result = None if section == "protect" else (ev.watch or ev.results)[0]
            protected = [t for t in analytics.active_torrents(session) if t.hash in ev.protected]
        return render(
            request, "partials/rule_preview.html", errors=[], result=result, protected=protected, section=section
        )

    @app.post("/rules/{section}/{index}")
    async def rule_update(request: Request, section: str, index: int):
        check_section(section)
        return await save_rule_form(request, section, index)

    # Files (SMB) ------------------------------------------------------------------

    @app.get("/files", response_class=HTMLResponse)
    def files_page(request: Request):
        with db(request) as session:
            scan = last_smb_scan(session)
        template = "partials/files_result.html" if is_htmx(request) else "files.html"
        return render(request, template, page="files", scan=scan, check=None)

    @app.post("/files/check", response_class=HTMLResponse)
    def files_check(request: Request):
        if not settings.smb_enabled:
            raise HTTPException(400, tr("SMB non configuré"))
        try:
            check = service.smb_check()
        except Exception as exc:
            check = {"error": f"{type(exc).__name__}: {exc}", "checked": [], "ok": False}
        return render(request, "partials/files_check.html", check=check)

    @app.post("/files/scan")
    def files_scan(request: Request):
        if not settings.smb_enabled:
            raise HTTPException(400, tr("SMB non configuré"))
        service.smb_scan_async()
        return _back(request, "/files", toast=tr("Analyse SMB lancée"))

    # Journal & misc -----------------------------------------------------------------

    @app.get("/journal", response_class=HTMLResponse)
    def journal(request: Request):
        with db(request) as session:
            entries = views.journal(session)
        return render(request, "journal.html", page="journal", entries=entries)

    @app.post("/collect")
    def collect_now(request: Request):
        service.collect()
        if service.last_error:
            return _back(request, toast=tr("Échec : {error}", error=service.last_error))
        return _back(request, toast=tr("Collecte terminée"))

    @app.get("/healthz", response_class=PlainTextResponse)
    def healthz(request: Request):
        with db(request) as session:
            session.scalar(select(Torrent.hash).limit(1))
        return "ok"

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        return PlainTextResponse(str(exc.detail), status_code=exc.status_code)

    return app
