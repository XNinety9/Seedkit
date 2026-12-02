import { readFileSync } from "node:fs";
const map = JSON.parse(readFileSync(new URL("./map.json", import.meta.url)));
export async function resolve(spec, ctx, next) {
  if (map[spec]) return { url: map[spec], shortCircuit: true, format: "module" };
  return next(spec, ctx);
}
export async function load(url, ctx, next) {
  if (url.startsWith("file://") && url.endsWith(".js")) return { ...(await next(url, ctx)), format: "module" };
  return next(url, ctx);
}
