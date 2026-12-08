// After `next build`: write the precache list and a build hash into out/sw.js.
// Every file of the static export is listed (route HTML as its directory URL, RSC
// payloads, JS, CSS, fonts, icons), except source maps and the worker itself.
//   node scripts/sw-precache.mjs [outDir]
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const out = path.resolve(process.argv[2] ?? path.join(here, "../out"));
const SKIP = [/\.map$/, /^sw\.js$/, /^precache-manifest\.json$/, /(^|\/)\.DS_Store$/];

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

const files = walk(out)
  .map((f) => path.relative(out, f).split(path.sep).join("/"))
  .filter((rel) => !SKIP.some((re) => re.test(rel)))
  .sort();

const hash = createHash("sha256");
const urls = [];
for (const rel of files) {
  hash.update(rel).update(readFileSync(path.join(out, rel)));
  if (rel === "index.html") urls.push("/");
  else if (rel.endsWith("/index.html")) urls.push(`/${rel.slice(0, -"index.html".length)}`);
  else urls.push(`/${rel}`);
}
const build = hash.digest("hex").slice(0, 12);

const swPath = path.join(out, "sw.js");
const sw = readFileSync(swPath, "utf8");
if (!sw.includes('"__SCP_BUILD__"') || !sw.includes('"__SCP_PRECACHE__"')) {
  throw new Error("out/sw.js has no placeholders (already processed?) — run next build again");
}
writeFileSync(swPath, sw.replace('"__SCP_BUILD__"', JSON.stringify(build)).replace('"__SCP_PRECACHE__"', JSON.stringify(urls)));
console.log(`sw.js: build ${build}, ${urls.length} files precached`);
