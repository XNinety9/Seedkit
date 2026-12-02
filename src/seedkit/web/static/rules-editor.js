// The rules editor: CodeMirror 6 on top of a <textarea data-editor="file|condition">, with server-side lint
// (/rules/lint), context-aware completion and a help panel fed by /rules/schema.json.
// No build step: the CodeMirror packages are vendored ES modules resolved by the page's import map.

import { EditorState } from "@codemirror/state";
import {
  Decoration, EditorView, MatchDecorator, ViewPlugin, drawSelection, highlightActiveLine,
  highlightActiveLineGutter, keymap, lineNumbers, placeholder,
} from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { HighlightStyle, bracketMatching, foldGutter, foldKeymap, indentUnit, syntaxHighlighting } from "@codemirror/language";
import { tags } from "@lezer/highlight";
import { yaml } from "@codemirror/lang-yaml";
import { autocompletion, completionKeymap, startCompletion } from "@codemirror/autocomplete";
import { forceLinting, lintGutter, lintKeymap, linter } from "@codemirror/lint";
import { highlightSelectionMatches, search, searchKeymap } from "@codemirror/search";

const BROWSER = typeof window !== "undefined";
const T = (BROWSER && window.SEEDKIT_I18N && window.SEEDKIT_I18N.editor) || {};
const t = (key, vars = {}) => (T[key] || key).replace(/\{(\w+)\}/g, (_, k) => vars[k] ?? "");

let schemaPromise = null;
const loadSchema = () => (schemaPromise ||= fetch("/rules/schema.json").then((r) => r.json()));

// Cursor context ---------------------------------------------------------------------------------------------
// Where the cursor is, read from the text (block style by indentation, flow style by brackets): the parser cannot
// tell a key being typed (no ":" yet) from a value, so the tree alone is not enough.

const KEY_LINE = /^(\s*)(-\s+)?([\w-]*)$/;
const VALUE_LINE = /^(\s*)(-\s+)?([\w-]+)\s*:\s*(.*)$/;

function blockParents(doc, lineNo, indent) {
  // Keys of the enclosing block mappings, outermost first, plus whether we are inside a list item.
  const path = [];
  let threshold = indent;
  for (let n = lineNo - 1; n >= 1 && threshold > 0; n--) {
    const text = doc.line(n).text;
    if (!text.trim() || text.trim().startsWith("#")) continue;
    const m = /^(\s*)(-\s+)?([\w-]+)?\s*(:)?/.exec(text);
    const lineIndent = m[1].length;
    const keyIndent = lineIndent + (m[2] ? m[2].length : 0);
    if (m[2] && keyIndent <= threshold && lineIndent < threshold) {
      // a list item: its keys are siblings of ours when we are indented like them
      path.unshift("[]");
      threshold = lineIndent;
      continue;
    }
    if (lineIndent < threshold && m[3] && m[4]) {
      path.unshift(m[3]);
      threshold = lineIndent;
    }
  }
  return path;
}

function flowState(text) {
  // Parse the flow part of a line: stack of keys opened by { or [, current key and whether we are after ":".
  const stack = [];
  let key = "", word = "", afterColon = false, quote = null;
  for (const ch of text) {
    if (quote) { if (ch === quote) quote = null; continue; }
    if (ch === '"' || ch === "'") { quote = ch; continue; }
    if (ch === "{" || ch === "[") { stack.push(afterColon ? key : ch === "[" ? "[]" : "{}"); key = ""; word = ""; afterColon = false; continue; }
    if (ch === "}" || ch === "]") { stack.pop(); afterColon = false; word = ""; continue; }
    if (ch === ",") { afterColon = false; word = ""; continue; }
    if (ch === ":") { key = word.trim(); word = ""; afterColon = true; continue; }
    word += ch;
  }
  return { stack: stack.filter((k) => k !== "{}"), key, afterColon, partial: word.trimStart() };
}

function cursorContext(state, pos, scope) {
  const doc = state.doc, line = doc.lineAt(pos);
  const before = line.text.slice(0, pos - line.from);
  let path, isValue = false, key = "", partial = "", quote = 0; // quote: the value starts with an opening quote
  let m;
  if ((m = KEY_LINE.exec(before))) {
    path = blockParents(doc, line.number, m[1].length + (m[2] ? m[2].length : 0));
    if (m[2]) path.push("[]");
    partial = m[3];
  } else if ((m = VALUE_LINE.exec(before))) {
    const indent = m[1].length + (m[2] ? m[2].length : 0);
    path = blockParents(doc, line.number, indent);
    if (m[2]) path.push("[]");
    const flow = m[4].trimStart();
    if (flow.startsWith("{") || flow.startsWith("[")) {
      const f = flowState(flow);
      path = path.concat([m[3]], f.stack);
      isValue = f.afterColon;
      key = f.afterColon ? f.key : "";
      quote = /^["']/.test(f.partial) ? 1 : 0;
      partial = f.partial.slice(quote);
    } else {
      isValue = true;
      key = m[3];
      quote = /^["']/.test(m[4]) ? 1 : 0;
      partial = m[4].slice(quote);
    }
  } else {
    return null;
  }
  // Normalise: drop list markers and work out where we are.
  const keys = path.filter((k) => k !== "[]");
  if (scope === "condition") keys.unshift("rules", "when");
  const inList = path[path.length - 1] === "[]";
  return { keys, inList, isValue, key, partial, quote, where: whereFrom(keys) };
}

function whereFrom(keys) {
  const i = keys.lastIndexOf("when");
  if (i >= 0) return "when";
  if (keys[keys.length - 1] === "select") return "select";
  if (keys[0] === "rules") return "rule";
  if (keys[0] === "protect") return "protect";
  return "top";
}

// Examples and values ----------------------------------------------------------------------------------------

const PLAIN = /^[A-Za-z_][\w .\/-]*$/;
const RESERVED = /^(true|false|yes|no|on|off|y|n|null|~)$/i;

function yamlScalar(value) {
  // A value as YAML: plain when that is unambiguous, double-quoted otherwise.
  const v = String(value);
  return PLAIN.test(v) && !RESERVED.test(v) && v.trim() === v ? v : JSON.stringify(v);
}

function uniqueName(text, name) {
  const taken = new Set([...text.matchAll(/^\s*(?:-\s+)?name:\s*(.+?)\s*$/gm)].map((m) => m[1].replace(/^["']|["']$/g, "")));
  if (!taken.has(name)) return name;
  let n = 2;
  while (taken.has(`${name} ${n}`)) n++;
  return `${name} ${n}`;
}

function insertExample(text, ruleYaml) {
  // Add a rule (a YAML list item written at column 0) at the end of the `rules:` list, keeping the file's
  // indentation. Returns the new text and the range of the inserted rule.
  const first = /^- name: (.*)$/m.exec(ruleYaml);
  const name = first[1].replace(/^["']|["']$/g, "");
  const unique = uniqueName(text, name);
  const rule = unique === name ? ruleYaml : ruleYaml.replace(/^- name: .*$/m, `- name: ${yamlScalar(unique)}`);
  const indentBy = (block, n) => block.replace(/\n$/, "").split("\n").map((l) => (l ? " ".repeat(n) + l : l)).join("\n");
  const lines = text.split("\n");
  const at = lines.findIndex((l) => /^rules:\s*(\[\s*\])?\s*(#.*)?$/.test(l));
  let before, block, after;
  if (at < 0) {
    before = text && !text.endsWith("\n") ? text + "\n" : text;
    before += "rules:\n";
    block = indentBy(rule, 2);
    after = "\n";
  } else if (/\[\s*\]/.test(lines[at])) {
    before = lines.slice(0, at).concat(["rules:"]).join("\n") + "\n";
    block = indentBy(rule, 2);
    after = "\n" + lines.slice(at + 1).join("\n");
  } else {
    let end = at; // last line belonging to the rules block
    let indent = null;
    for (let i = at + 1; i < lines.length; i++) {
      const l = lines[i];
      if (!l.trim() || l.trimStart().startsWith("#")) continue;
      if (!/^[\s-]/.test(l)) break;
      if (indent === null) indent = /^(\s*)-/.exec(l)?.[1].length ?? 2;
      end = i;
    }
    before = lines.slice(0, end + 1).join("\n") + "\n";
    block = indentBy(rule, indent ?? 2);
    const rest = lines.slice(end + 1).join("\n");
    after = "\n" + rest;
  }
  const out = (before + block + after).replace(/\n+$/, "\n");
  return { text: out, from: before.length, to: before.length + block.length };
}

function renderExamples(container, schema, view, scope) {
  container.innerHTML = "";
  for (const group of ["simple", "advanced"]) {
    const items = schema.examples.filter((e) => e.group === group);
    if (!items.length) continue;
    const row = el("div", "sk-examples-row");
    row.append(el("span", "sk-examples-label", t(group === "simple" ? "Exemples simples" : "Exemples avancés")));
    for (const e of items) {
      const b = el("button", "btn sm ghost sk-example", e.title);
      b.type = "button";
      b.title = e.help;
      b.addEventListener("click", () => {
        const doc = view.state.doc.toString();
        if (scope === "condition") {
          view.dispatch({ changes: { from: 0, to: doc.length, insert: e.when }, selection: { anchor: 0, head: e.when.length } });
        } else {
          const r = insertExample(doc, e.rule);
          view.dispatch({ changes: { from: 0, to: doc.length, insert: r.text }, selection: { anchor: r.from, head: r.to }, scrollIntoView: true });
        }
        view.focus();
      });
      row.append(b);
    }
    container.append(row);
  }
}

// Completion -------------------------------------------------------------------------------------------------

function infoNode(title, lines) {
  const div = document.createElement("div");
  div.className = "sk-info";
  const h = document.createElement("b");
  h.textContent = title;
  div.append(h);
  for (const [label, value] of lines) {
    if (!value) continue;
    const p = document.createElement("div");
    if (label) {
      const l = document.createElement("span");
      l.className = "sk-info-label";
      l.textContent = label + " ";
      p.append(l);
    }
    p.append(document.createTextNode(value));
    div.append(p);
  }
  return div;
}

function fieldInfo(name, f) {
  return () => infoNode(`${name} — ${f.label}`, [
    ["", f.help],
    [t("Type"), t(`kind:${f.kind}`)],
    [t("Valeurs"), f.values ? f.values.join(", ") : ""],
    [t("Exemple"), `${name}: ${f.example}`],
  ]);
}

function insertPair(name, value) {
  // Insert "name: value" and select the value so it can be typed over.
  return (view, completion, from, to) => {
    const text = `${name}: ${value}`;
    const start = from + name.length + 2;
    const quoted = /^".*"$/.test(value);
    view.dispatch({
      changes: { from, to, insert: text },
      selection: { anchor: start + (quoted ? 1 : 0), head: start + value.length - (quoted ? 1 : 0) },
    });
  };
}

function numericValues(f) {
  const raw = f.example.replace(/^"|"$/g, "").replace(/^(>=|<=|==|!=|>|<)\s*/, "");
  return ["<", "<=", ">", ">=", "==", "!="].map((op) => `"${op} ${raw}"`).concat([`"${raw}..${raw}"`]);
}

function presentKeys(state, pos) {
  // Keys already present in the current rule (block style), to avoid offering them again.
  const doc = state.doc, present = new Set();
  const here = doc.lineAt(pos);
  const indentOf = (text) => /^(\s*)(-\s+)?/.exec(text)[0].length;
  const own = indentOf(here.text);
  for (const dir of [-1, 1]) {
    for (let n = here.number + dir; n >= 1 && n <= doc.lines; n += dir) {
      const text = doc.line(n).text;
      if (!text.trim()) continue;
      const m = /^(\s*)(-\s+)?([\w-]+)\s*:/.exec(text);
      if (!m) continue;
      const ind = m[1].length + (m[2] ? m[2].length : 0);
      if (ind < own || (dir === -1 && m[2] && ind === own && n !== here.number)) { if (m[2] && ind === own) present.add(m[3]); break; }
      if (ind === own) { present.add(m[3]); if (m[2]) break; }
      if (dir === 1 && /^\s*-\s/.test(text) && m[1].length < own) break;
    }
  }
  return present;
}

function ruleAction(state, pos) {
  // The action of the rule around the cursor (block style), "propose" by default.
  const doc = state.doc;
  for (let n = doc.lineAt(pos).number; n >= 1; n--) {
    const text = doc.line(n).text;
    const m = /action\s*:\s*(\w+)/.exec(text);
    if (m) return m[1];
    if (/^\s*-\s/.test(text)) break;
  }
  return "propose";
}

function completions(scope) {
  return async (cx) => {
    const schema = await loadSchema();
    const ctx = cursorContext(cx.state, cx.pos, scope);
    if (!ctx) return null;
    const word = cx.matchBefore(/[\w"<>=!.\s-]*$/);
    if (!cx.explicit && !ctx.partial && !ctx.isValue) return null;
    const from = cx.pos - ctx.partial.length;
    let options = [];
    if (!ctx.isValue) {
      if (ctx.where === "when") {
        options = Object.entries(schema.fields).map(([name, f]) => ({
          label: name, detail: f.label, type: f.global ? "constant" : "property",
          info: fieldInfo(name, f), apply: insertPair(name, f.example), boost: f.global ? -1 : 0,
        }));
        for (const [name, help] of Object.entries(schema.combinators)) {
          options.push({ label: name, type: "keyword", detail: t("combinaison"), info: () => infoNode(name, [["", help]]),
            apply: name === "not" ? `${name}: { }` : `${name}: [ ]` });
        }
      } else if (ctx.where === "rule" || ctx.where === "protect") {
        const action = ruleAction(cx.state, cx.pos);
        const present = presentKeys(cx.state, cx.pos);
        const allowed = ctx.where === "protect" ? schema.protect_keys : Object.keys(schema.rule_keys);
        options = allowed
          .filter((k) => !present.has(k) && (ctx.where === "protect" || schema.rule_keys[k].actions.includes(action)))
          .map((k) => ({ label: k, type: "property", info: () => infoNode(k, [["", schema.rule_keys[k]?.help || ""]]),
            apply: k === "when" ? "when: { }" : `${k}: ` }));
      } else if (ctx.where === "select") {
        options = Object.entries(schema.select_keys).map(([k, help]) => ({ label: k, type: "property",
          info: () => infoNode(k, [["", help]]), apply: `${k}: ` }));
      } else {
        options = Object.entries(schema.top_keys).map(([k, help]) => ({ label: k, type: "property",
          info: () => infoNode(k, [["", help]]), apply: k === "version" ? "version: 1" : `${k}:\n  - ` }));
      }
    } else {
      const f = ctx.where === "when" ? schema.fields[ctx.key] : null;
      const rk = schema.rule_keys[ctx.key];
      if (f && f.suggestions && f.suggestions.length) options = f.suggestions.map((v) => ({ label: yamlScalar(v), type: "enum" }));
      else if (f && f.values) options = f.values.map((v) => ({ label: v, type: "enum" }));
      else if (f && ["size", "duration", "float", "int"].includes(f.kind)) options = numericValues(f).map((v) => ({ label: v, type: "text" }));
      else if (rk && rk.values) options = rk.values.map((v) => ({ label: v, type: "enum", info: rk.help }));
      else if (["enabled", "notify", "delete_files"].includes(ctx.key)) options = ["true", "false"].map((v) => ({ label: v, type: "enum" }));
      else if (ctx.key === "order_by") options = Object.entries(schema.fields).filter(([, x]) => ["size", "duration", "float", "int"].includes(x.kind) && !x.global).map(([n, x]) => ({ label: n, detail: x.label, type: "property" }));
    }
    if (!options.length) return null;
    // a value replaces its opening quote too: the options carry their own quotes
    return { from: ctx.isValue ? from - ctx.quote : from, options, validFor: /^["']?[\w<>=!. -]*$/ };
  };
}

// Lint ---------------------------------------------------------------------------------------------------------

function lintSource(scope, onResult) {
  let seq = 0, last = [];
  return async (view) => {
    const id = ++seq;
    const body = new URLSearchParams({ text: view.state.doc.toString(), scope });
    let data;
    try {
      data = await (await fetch("/rules/lint", { method: "POST", body })).json();
    } catch {
      return last;
    }
    if (id !== seq) return last; // a newer request is on its way
    const doc = view.state.doc;
    const offset = (line, col) => {
      if (line >= doc.lines) return doc.length;
      const l = doc.line(line + 1);
      return Math.min(l.from + col, l.to);
    };
    last = data.diagnostics.map((d) => {
      const from = offset(d.line, d.col);
      return { from, to: Math.max(offset(d.end_line, d.end_col), Math.min(from + 1, doc.length)), severity: d.severity, message: d.message };
    });
    onResult(data.diagnostics);
    return last;
  };
}

function renderDiagnostics(list, view, diagnostics) {
  if (!list) return;
  list.innerHTML = "";
  const errors = diagnostics.filter((d) => d.severity === "error").length;
  const warnings = diagnostics.length - errors;
  const head = document.createElement("div");
  head.className = "sk-diag-head " + (errors ? "bad" : warnings ? "warn" : "ok");
  head.textContent = diagnostics.length
    ? [errors && t("{n} erreur(s)", { n: errors }), warnings && t("{n} avertissement(s)", { n: warnings })].filter(Boolean).join(" · ")
    : t("Aucun problème");
  list.append(head);
  for (const d of diagnostics) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "sk-diag " + d.severity;
    b.innerHTML = `<span class="sk-diag-pos"></span><span class="sk-diag-msg"></span>`;
    b.firstChild.textContent = t("ligne {n}", { n: d.line + 1 });
    b.lastChild.textContent = d.message;
    b.addEventListener("click", () => {
      const line = view.state.doc.line(Math.min(d.line + 1, view.state.doc.lines));
      view.dispatch({ selection: { anchor: Math.min(line.from + d.col, line.to) }, scrollIntoView: true });
      view.focus();
    });
    list.append(b);
  }
}

// Help panel ---------------------------------------------------------------------------------------------------

const GROUPS = [
  ["Texte", ["str", "tags", "text"]],
  ["États", ["bool", "duplicate"]],
  ["Tailles", ["size"]],
  ["Durées", ["duration"]],
  ["Nombres", ["float", "int"]],
];

function insertField(view, scope, name, example) {
  const state = view.state, pos = state.selection.main.head;
  const line = state.doc.lineAt(pos);
  const ctx = cursorContext(state, pos, scope);
  if (ctx && !ctx.isValue && ctx.where === "when") {
    view.dispatch({ changes: { from: pos - ctx.partial.length, to: pos, insert: `${name}: ${example}` } });
  } else {
    const indent = /^(\s*)(-\s+)?/.exec(line.text)[0].replace(/-/, " ").length;
    const insert = `\n${" ".repeat(indent)}${name}: ${example}`;
    view.dispatch({ changes: { from: line.to, insert }, selection: { anchor: line.to + insert.length } });
  }
  view.focus();
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function renderCard(card, schema, ctx, view, scope) {
  card.innerHTML = "";
  const name = ctx && (ctx.isValue ? ctx.key : ctx.partial);
  const f = ctx && ctx.where === "when" && schema.fields[name];
  if (f) {
    card.append(el("div", "sk-card-title", `${name}`), el("div", "sk-card-label", f.label), el("p", "sk-card-help", f.help));
    const dl = el("dl", "sk-card-facts");
    const fact = (k, v) => { if (v) { dl.append(el("dt", "", k), el("dd", "mono", v)); } };
    fact(t("Type"), t(`kind:${f.kind}`) + (f.global ? ` · ${t("condition globale")}` : ""));
    fact(t("Opérateurs"), f.operators.filter((o) => !["in", "is", "is_not", "contains", "regex"].includes(o)).join("  "));
    fact(t("Valeurs"), f.values && f.values.join(", "));
    fact(t("Exemple"), `${name}: ${f.example}`);
    card.append(dl);
    if (!ctx.isValue) {
      const b = el("button", "btn sm", t("Insérer"));
      b.type = "button";
      b.addEventListener("click", () => insertField(view, scope, name, f.example));
      card.append(b);
    }
    return;
  }
  const rk = ctx && (ctx.where === "rule" || ctx.where === "protect") && schema.rule_keys[name];
  if (rk) {
    card.append(el("div", "sk-card-title", name), el("p", "sk-card-help", rk.help));
    if (rk.values) card.append(el("div", "mono sk-card-label", rk.values.join(" · ")));
    return;
  }
  if (ctx && ctx.where === "when") {
    card.append(el("div", "sk-card-title", t("Conditions")), el("p", "sk-card-help", t("Toutes les conditions doivent être vraies. Tape le début d'un champ ou Ctrl-Espace pour la liste.")));
    const dl = el("dl", "sk-card-facts");
    for (const [k, help] of Object.entries(schema.combinators)) dl.append(el("dt", "mono", k), el("dd", "", help));
    card.append(dl);
    return;
  }
  card.append(el("div", "sk-card-title", t("Structure d'une règle")));
  const pre = el("pre", "sk-card-pre", scope === "condition"
    ? "ratio: \"< 0.1\"\nseed_time: \">= 30d\"\nany:\n  - { tag: keep }\n  - { hnr: at_risk }"
    : "rules:\n  - name: …\n    action: watch\n    when:\n      ratio: \"< 0.1\"");
  card.append(pre);
  const dl = el("dl", "sk-card-facts");
  for (const [k, v] of Object.entries(schema.rule_keys)) dl.append(el("dt", "mono", k), el("dd", "", v.help));
  if (scope !== "condition") card.append(dl);
}

function renderFieldList(container, schema, view, scope) {
  container.innerHTML = "";
  const input = el("input", "sk-search");
  input.type = "search";
  input.placeholder = t("Chercher un champ…");
  const lists = el("div", "sk-groups");
  container.append(input, lists);
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    lists.innerHTML = "";
    const entries = Object.entries(schema.fields);
    const groups = GROUPS.map(([label, kinds]) => [label, entries.filter(([n, f]) => kinds.includes(f.kind) && !f.global)]);
    groups.push(["Globales", entries.filter(([, f]) => f.global)]);
    for (const [label, items] of groups) {
      const shown = items.filter(([n, f]) => !q || n.includes(q) || f.label.toLowerCase().includes(q) || f.help.toLowerCase().includes(q));
      if (!shown.length) continue;
      lists.append(el("div", "sk-group-title", t(label)));
      for (const [n, f] of shown) {
        const b = el("button", "sk-field");
        b.type = "button";
        b.title = f.help;
        b.append(el("span", "mono", n), el("span", "muted", f.label));
        b.addEventListener("click", () => insertField(view, scope, n, f.example));
        lists.append(b);
      }
    }
  };
  input.addEventListener("input", draw);
  draw();
}

// Highlighting ------------------------------------------------------------------------------------------------

const highlight = HighlightStyle.define([
  { tag: tags.definition(tags.propertyName), class: "tok-key" },
  { tag: tags.string, class: "tok-string" },
  { tag: tags.content, class: "tok-plain" },
  { tag: tags.lineComment, class: "tok-comment" },
  { tag: [tags.separator, tags.punctuation, tags.squareBracket, tags.brace], class: "tok-punct" },
]);

const valueMarks = new MatchDecorator({
  regexp: /(>=|<=|==|!=|[<>]|\.\.)|(\b\d+(?:[.,]\d+)?\s*(?:[KMGTP]i?B|[KMGTP][oB]|min|mois|ans?|sem|mo|[smhdjwy])?\b)|\b(true|false|null)\b/g,
  decoration: (m) => Decoration.mark({ class: m[1] ? "tok-op" : m[2] ? "tok-number" : "tok-bool" }),
});
const valuePlugin = ViewPlugin.fromClass(class {
  constructor(view) { this.decorations = valueMarks.createDeco(view); }
  update(u) { this.decorations = valueMarks.updateDeco(u, this.decorations); }
}, { decorations: (v) => v.decorations });

const theme = EditorView.theme({
  "&": { backgroundColor: "var(--surface-2)", color: "var(--text)", border: "1px solid var(--border)", borderRadius: "var(--radius)", fontSize: "13px" },
  "&.cm-focused": { outline: "2px solid color-mix(in srgb, var(--accent) 45%, transparent)", outlineOffset: "-1px" },
  ".cm-scroller": { fontFamily: "var(--mono)", lineHeight: "1.65" },
  ".cm-content": { caretColor: "var(--accent)", padding: "10px 0" },
  ".cm-gutters": { backgroundColor: "transparent", color: "var(--muted)", borderRight: "1px solid var(--border)" },
  ".cm-activeLine": { backgroundColor: "color-mix(in srgb, var(--accent) 6%, transparent)" },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--text)" },
  ".cm-selectionBackground, &.cm-focused .cm-selectionBackground": { backgroundColor: "color-mix(in srgb, var(--accent) 22%, transparent) !important" },
  ".cm-tooltip": { backgroundColor: "var(--surface)", color: "var(--text)", border: "1px solid var(--border)", borderRadius: "10px", boxShadow: "0 8px 24px rgb(0 0 0 / .18)" },
  ".cm-tooltip-autocomplete > ul > li[aria-selected]": { backgroundColor: "color-mix(in srgb, var(--accent) 18%, transparent)", color: "var(--text)" },
  ".cm-completionDetail": { color: "var(--muted)", fontStyle: "normal", marginLeft: "8px" },
  ".cm-completionInfo": { padding: "10px 12px", maxWidth: "340px" },
  ".cm-panels": { backgroundColor: "var(--surface)", color: "var(--text)", borderColor: "var(--border)" },
  ".cm-searchMatch": { backgroundColor: "color-mix(in srgb, var(--status-warning) 30%, transparent)" },
  ".cm-lintRange-error": { backgroundImage: "none", textDecoration: "underline wavy var(--status-critical)", textUnderlineOffset: "3px" },
  ".cm-lintRange-warning": { backgroundImage: "none", textDecoration: "underline wavy var(--status-warning)", textUnderlineOffset: "3px" },
  ".cm-diagnostic": { padding: "6px 10px", borderLeftWidth: "3px" },
  ".cm-diagnostic-error": { borderLeftColor: "var(--status-critical)" },
  ".cm-diagnostic-warning": { borderLeftColor: "var(--status-warning)" },
});

// Attach -------------------------------------------------------------------------------------------------------

const views = [];

function attach(textarea) {
  const scope = textarea.dataset.editor === "condition" ? "condition" : "file";
  const root = textarea.closest("[data-editor-root]") || textarea.parentElement;
  const panel = root.querySelector("[data-help-panel]");
  const list = root.querySelector("[data-diagnostics]");
  const card = panel && (panel.querySelector("[data-help-card]") || panel);
  const fields = panel && panel.querySelector("[data-help-fields]");
  const examples = root.querySelector("[data-examples]");
  let mirrorTimer, helpTimer, view;

  const mirror = () => {
    clearTimeout(mirrorTimer);
    mirrorTimer = setTimeout(() => {
      textarea.value = view.state.doc.toString();
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
    }, 300);
  };
  const help = () => {
    if (!card) return;
    clearTimeout(helpTimer);
    helpTimer = setTimeout(async () => {
      const schema = await loadSchema();
      renderCard(card, schema, cursorContext(view.state, view.state.selection.main.head, scope), view, scope);
    }, 150);
  };

  view = new EditorView({
    parent: textarea.parentElement,
    state: EditorState.create({
      doc: textarea.value,
      extensions: [
        lineNumbers(), highlightActiveLineGutter(), foldGutter(), lintGutter(), history(), drawSelection(),
        highlightActiveLine(), bracketMatching(), highlightSelectionMatches(), search({ top: true }),
        indentUnit.of("  "), EditorState.tabSize.of(2), yaml(), syntaxHighlighting(highlight), valuePlugin, theme,
        placeholder(scope === "condition" ? 'ratio: "< 0.1"' : "rules:"),
        autocompletion({ override: [completions(scope)], icons: false, activateOnTyping: true }),
        linter(lintSource(scope, (d) => renderDiagnostics(list, view, d)), { delay: 400 }),
        keymap.of([
          { key: "Mod-s", preventDefault: true, run: () => { textarea.value = view.state.doc.toString(); textarea.form?.requestSubmit(); return true; } },
          { key: "Mod-Space", run: startCompletion },
          indentWithTab, ...completionKeymap, ...defaultKeymap, ...historyKeymap, ...searchKeymap, ...foldKeymap, ...lintKeymap,
        ]),
        EditorView.updateListener.of((u) => {
          if (u.docChanged) mirror();
          if (u.docChanged || u.selectionSet) help();
        }),
        EditorView.contentAttributes.of({ "aria-label": textarea.getAttribute("aria-label") || "YAML" }),
      ],
    }),
  });
  textarea.parentElement.insertBefore(view.dom, textarea);
  textarea.hidden = true;
  textarea.form?.addEventListener("submit", () => { textarea.value = view.state.doc.toString(); });
  root.classList.add("has-editor");
  if (fields) loadSchema().then((schema) => renderFieldList(fields, schema, view, scope));
  if (examples) loadSchema().then((schema) => renderExamples(examples, schema, view, scope));
  help();
  forceLinting(view);
  views.push({ view, textarea });
  return view;
}

export { cursorContext, flowState, insertExample, yamlScalar }; // exported for the Node check script

if (BROWSER) window.SeedkitEditor = {
  attach,
  refresh() {
    for (const { view, textarea } of views) {
      // the textarea may have been changed by the page (mode switch): take it back if it differs
      if (textarea.value !== view.state.doc.toString() && document.activeElement !== view.contentDOM) {
        view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: textarea.value } });
      }
      view.requestMeasure();
    }
  },
};

if (BROWSER) for (const textarea of document.querySelectorAll("textarea[data-editor]")) attach(textarea);
