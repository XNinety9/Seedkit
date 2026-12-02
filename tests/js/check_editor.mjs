import { EditorState } from "@codemirror/state";
const { cursorContext, insertExample, yamlScalar } = await import(new URL("../../src/seedkit/web/static/rules-editor.js", import.meta.url));
let fails = 0;
function check(name, text, scope, expect) {
  const pos = text.indexOf("|"); const doc = text.replace("|", "");
  const ctx = cursorContext(EditorState.create({ doc }), pos, scope);
  const got = ctx && { where: ctx.where, isValue: ctx.isValue, key: ctx.key, partial: ctx.partial, ...(ctx.quote ? { quote: ctx.quote } : {}) };
  const ok = JSON.stringify(got) === JSON.stringify(expect);
  if (!ok) fails++;
  console.log(ok ? "ok  " : "FAIL", name, ok ? "" : JSON.stringify(got) + " != " + JSON.stringify(expect));
}
const file = "version: 1\nrules:\n  - name: A\n    action: watch\n    when:\n      ratio: \"< 1\"\n      ";
check("block key in when", file + "se|", "file", { where: "when", isValue: false, key: "", partial: "se" });
check("block value in when", "rules:\n  - name: A\n    when:\n      hnr: at|", "file", { where: "when", isValue: true, key: "hnr", partial: "at" });
check("rule key", "rules:\n  - name: A\n    ac|", "file", { where: "rule", isValue: false, key: "", partial: "ac" });
check("rule key first in item", "rules:\n  - na|", "file", { where: "rule", isValue: false, key: "", partial: "na" });
check("action value", "rules:\n  - name: A\n    action: wa|", "file", { where: "rule", isValue: true, key: "action", partial: "wa" });
check("top key", "ver|", "file", { where: "top", isValue: false, key: "", partial: "ver" });
check("select key", "rules:\n  - name: A\n    select:\n      or|", "file", { where: "select", isValue: false, key: "", partial: "or" });
check("flow key", "rules:\n  - name: A\n    when: { ratio: \"< 1\", se|", "file", { where: "when", isValue: false, key: "", partial: "se" });
check("flow value", "rules:\n  - name: A\n    when: { hnr: at|", "file", { where: "when", isValue: true, key: "hnr", partial: "at" });
check("flow nested any", "rules:\n  - name: A\n    when: { any: [ { rat|", "file", { where: "when", isValue: false, key: "", partial: "rat" });
check("condition root key", "rat|", "condition", { where: "when", isValue: false, key: "", partial: "rat" });
check("condition value", "ratio: \"<|", "condition", { where: "when", isValue: true, key: "ratio", partial: "<", quote: 1 });
check("condition any item", "any:\n  - rat|", "condition", { where: "when", isValue: false, key: "", partial: "rat" });
check("protect when", "protect:\n  - name: K\n    when:\n      ta|", "file", { where: "when", isValue: false, key: "", partial: "ta" });
check("quoted value keeps its quote", "rules:\n  - name: A\n    when:\n      size: \"<|", "file", { where: "when", isValue: true, key: "size", partial: "<", quote: 1 });
check("second rule key", "rules:\n  - name: A\n    when: { ratio: '< 1' }\n  - name: B\n    no|", "file", { where: "rule", isValue: false, key: "", partial: "no" });
function same(name, got, expect) {
  const ok = JSON.stringify(got) === JSON.stringify(expect);
  if (!ok) fails++;
  console.log(ok ? "ok  " : "FAIL", name, ok ? "" : JSON.stringify(got) + " != " + JSON.stringify(expect));
}
const RULE = "- name: Low\n  action: watch\n  when:\n    ratio: \"< 0.1\"\n";
const ins = (text) => { const r = insertExample(text, RULE); return r.text; };
same("insert after template-style rules (indent 2)",
  ins("version: 1\nrules:\n  - name: A\n    when: { ratio: '< 1' }\n"),
  "version: 1\nrules:\n  - name: A\n    when: { ratio: '< 1' }\n  - name: Low\n    action: watch\n    when:\n      ratio: \"< 0.1\"\n");
same("insert after rewritten rules (indent 0) before protect",
  ins("rules:\n- name: A\n  when:\n    tag: x\nprotect:\n- name: K\n  when:\n    tag: keep\n"),
  "rules:\n- name: A\n  when:\n    tag: x\n- name: Low\n  action: watch\n  when:\n    ratio: \"< 0.1\"\nprotect:\n- name: K\n  when:\n    tag: keep\n");
same("empty list", ins("version: 1\nrules: []\n"), "version: 1\nrules:\n  - name: Low\n    action: watch\n    when:\n      ratio: \"< 0.1\"\n");
same("no rules key", ins("version: 1\n"), "version: 1\nrules:\n  - name: Low\n    action: watch\n    when:\n      ratio: \"< 0.1\"\n");
same("empty file", ins(""), "rules:\n  - name: Low\n    action: watch\n    when:\n      ratio: \"< 0.1\"\n");
same("taken name gets a number", ins("rules:\n  - name: Low\n    when: { tag: a }\n").includes("  - name: Low 2\n"), true);
const r = insertExample("rules:\n  - name: A\n    when: { tag: a }\n", RULE);
same("selection covers the inserted rule", r.text.slice(r.from, r.to).startsWith("  - name: Low"), true);
same("scalar plain", yamlScalar("Acme"), "Acme");
same("scalar with colon is quoted", yamlScalar("Acme: HD"), '"Acme: HD"');
same("scalar that looks like a bool is quoted", yamlScalar("yes"), '"yes"');
process.exit(fails ? 1 : 0);
