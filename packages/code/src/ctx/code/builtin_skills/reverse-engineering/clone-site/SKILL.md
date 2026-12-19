---
name: clone-site
description: >-
  Clone and reverse a public website with plain local CLI tools: mirror every
  reachable page plus CSS/JS/images, then pretty-print and read the HTML, JS,
  CSS, TS and React bundles to recover routes, API endpoints, components and
  real logic. Use when asked to clone, copy, mirror or reverse engineer a web
  page or app. All scratch work happens in /tmp; only the finished site is
  returned as a folder.
category: reverse-engineering
---

# clone-site: mirror first, reverse second

You already know these tools. This file lists only the fastest command per target, and the traps that waste turns.

## The loop

1. **Route**: `curl -sIL U` plus the first 4 KB of the body decides the row: static, SSR, SPA, docs, gated. Never mirror before you know what kind of site you have.
2. **Inventory**: mirror once with `wget`, then count pages, assets and bytes. The mirror is the complete listing; do not re-curl pages one by one.
3. **Slice**: pretty-print a bundle once to a file, then grep that file around a needle. Never read a minified file whole.
4. **Answer**: every asked item backed by evidence, then hand back the one folder. Stop; do not re-verify what you already saw.

Aim for 2–4 tool calls: one batched recon call, the mirror, one or two slices, then the folder.

## Rules

- **All scratch in `/tmp`.** Work in `D=${TMPDIR:-/tmp}/re/<host>`: mirror, pretty prints and probes go there. Nothing is written into the repo while you work. Reuse an existing extraction instead of redoing it.
- **Mirror, do not retype.** The site's own bytes beat anything you rewrite. A hand-rebuilt page is a last resort, never the first move.
- **Only the final site leaves `/tmp`.** When it is verified, copy the clean mirror to one deliverable folder (`<cwd>/<host>-clone/`) and return that. Everything else stays behind in `/tmp`.
- **Stay public.** Sign-in, payment and account-gated pages are not browser-shipped; do not try to bypass them. Say what was unreachable.
- **Never `cat` a big or minified file.** Slice it: `rg -o --no-filename '.{0,200}NEEDLE.{0,200}' F | head`. Pretty-print once to a file, then grep that file.
- **`rg -uu` on mirrored trees.** Plain `rg` skips hidden and ignored files, and bundlers hide code there (`.vite/`, `.webpack/`, `_next/`).
- **Batch independent probes into ONE shell call** with `;` and `echo '--- name'` markers. Quote the markers: zsh expands a bare `==x`. Cap every output with `head` or `-m`.
- **Evidence over guesses.** Mark each claim **seen** (file:line, endpoint, selector) or **inferred** (from names, imports, flow). Something you did not find is **unknown**, not "absent". Static reading is not observed execution.
- **A missing tool is not a blocker.** Use the fallback in the same row, or ask before installing anything.

## First move: paste and run

Set the target once, then recon in one call:
```sh
U=https://example.com; H=$(printf %s "$U" | sed -E 's#https?://##; s#/.*##'); D=${TMPDIR:-/tmp}/re/$H
mkdir -p $D; echo "DIR $D"
curl -sIL "$U" | rg -i '^(HTTP/|content-type|server|x-powered-by|location)' | head
echo '--- STACK'; curl -sL "$U" | rg -o -i '(vite|webpack|next|nuxt|remix|svelte|astro|docusaurus|vitepress|mkdocs|hugo|gatsby|react|vue|angular|tanstack|tailwind|wordpress|shopify|framer|webflow)[a-z0-9@/_-]*' | sort -u | head -30
echo '--- ROUTES'; curl -sL "$U" | rg -o 'href="/[a-z][^"]*"' | rg -v '/assets|\.(css|js|png|svg|woff2?)' | sort -u | head -40
```

Then mirror into `$D/site`:
```sh
cd $D && wget --mirror --page-requisites --convert-links --adjust-extension \
  --no-parent --no-host-directories --restrict-file-names=windows \
  --timeout=20 --tries=3 "$U"
echo '--- COUNT'; find site -type f | wc -l; du -sh site
echo '--- PAGES'; find site -name '*.html' | sort | head -60
```

## Router

| Target (detect) | Fastest path |
|---|---|
| Any site (always first) | `curl -sIL U` for headers, then the recon block above. `server:` and `x-powered-by` name the host; asset hashes (`/assets/index-abc123.js`) mean Vite, `/_next/` means Next, `/wp-content/` means WordPress. Decide static vs SSR vs SPA before mirroring. |
| Static / marketing HTML | Mirror it, then pretty-print: `npx -y js-beautify@1 --type html page.html > page.pretty.html` (or `npx -y prettier@3 --parser html`). Extract text without reading tags: strip `<script>` then tags with a small `python3` regex, as in the checklist below. |
| SSR (Next / Remix / Nuxt / SvelteKit / Astro) | The HTML is already rendered: the copy is in the page. Inline state is the gold: `rg -o '(__NEXT_DATA__\|__INITIAL_STATE__\|__NUXT__\|__APOLLO_STATE__)' page.html`, then `jq` the JSON blob. Route/data files live under `/_next/static/chunks/`, `/_nuxt/`, `/_app/immutable/`. |
| SPA (Vite / React / Vue) | The HTML is a shell; logic is in `/assets/*.js`. Mirror, then pretty-print every bundle. The entry chunk names lazy chunks (`__vite__mapDeps`, `import("./x.js")`): read those to find every page even if it is not linked in HTML. |
| Docs site (Docusaurus / VitePress / MkDocs / Hugo) | Mirror `--page-requisites`; it pulls the whole content tree. Content is usually in the HTML already, or under `docs/`. Search headings: `rg -o '<h[1-3][^>]*>[^<]*' page.html`. |
| Gated app (login / dashboard) | Mirror only the public surface. Map the gated routes from the bundle's route table, then stop: `rg -o 'path:\s*"[^"]+"' *.js | sort -u`. Say which routes need an account and were not reachable. |
| Minified JS bundle | Find `sourceMappingURL` first: `rg -l 'sourceMappingURL' assets`. If a `.map` has `sourcesContent`, `jq -r '.sourcesContent[]' F.map` gives the original source. No map: `npx -y prettier@3 --parser babel --print-width 100 F > F.pretty.js`. |
| CSS / design tokens | `rg -o ':root\{[^}]*\}' *.css` for the palette and spacing vars. Fonts: `rg -o '@font-face\{[^}]*\}' *.css`. Tailwind is recognizable by `--tw-*` vars. Assets pulled by CSS: `rg -o 'url\([^)]+\)' *.css | sort -u`. Breakpoints: `rg -o '@media[^{]+' *.css | sort -u`. |
| TS / React components | In pretty bundles, components are `function Name(` returning `jsx(...)`/`createElement`, or `forwardRef`/`memo`/`lazy` wrappers. Hooks: `rg -o 'use[A-Z][a-zA-Z]+' *.js | sort -u`. State: `rg -o 'create\(|useState|useReducer|createContext|useContext'`. Router: `rg -o 'path:\s*"[^"]+"'`. Query keys: `rg -o 'queryKey:\s*\[[^]]+\]'`. Validation: `rg -o 'z\.[a-z]+\(|yup\.|valibot'`. JSX runtime: `rg -o 'jsxDEV|jsx-runtime|react-dom'`. |
| API surface | `rg -o --no-filename '/api/[a-zA-Z0-9/_.-]+' *.js | sort -u` (note `-o --no-filename`, not `-ho`). Then read one call site: `rg -n -o '.{0,80}fetch\([^)]{0,80}' index.pretty.js | head`. |
| Third-party hosts / storage | `rg -o --no-filename 'https?://[a-zA-Z0-9.-]+' *.js | rg -v 'w3\.org|schema\.org|localhost' | sort | uniq -c | sort -rn`. Storage keys: `rg -o --no-filename '(localStorage|sessionStorage)\.(get|set)Item\("[^"]+"' *.js | sort -u`. |
| Inline JSON / forms / meta | `rg -o '<script[^>]*type="application/json"[^>]*>[^<]*' page.html`; forms and fields: `rg -o '<(form|input|button)[^>]*>' page.html | head`; meta/OG: `rg -o '<meta[^>]+>' page.html`. |
| Website runtime behavior | Static reading stops here. Use `monad-browser` for the real browser (raw CDP, compact snapshots): `npx monad-browser install` once, then `npx monad-browser open URL`, `npx monad-browser snapshot -i` (accessibility tree with `@N` refs), `npx monad-browser network` (requests, routes, HAR) and `npx monad-browser eval '<js>'`. Only when the user asks for behavior, not for a copy. |

## Speed patterns

- **`curl` before `wget`.** One HEAD request and 4 KB of body tell you the stack and the routes; mirroring is the expensive step, so do it once.
- **Decide SSR vs SPA early.** SSR: read the HTML. SPA: the HTML is empty, so the JS is the site. Mirroring an SPA only for its shell wastes a pass.
- **Pretty-print once, grep many.** `prettier`/`js-beautify` on every file is the cost; a pretty file can be sliced a hundred times for free.
- **Go from the boundary inward.** In JS, find the `fetch`/IPC/native call, then its caller, then the component, then the route. Do not read a bundle top to bottom.
- **Compare by inventory first.** Page list, asset list, `:root` vars and route table are cheap diffs; diff those before diffing any code.
- **Reuse the extraction.** `$D` persists between calls: if the mirror exists, do not re-mirror; if a pretty file exists, do not re-pretty it.

## Answer format

- Lead with what the site is and how it is built (stack, SSR/SPA), then the answer to each asked question.
- Tag every claim **seen** (file:line, endpoint, selector) or **inferred** (from names, imports, flow). Say **unknown** where evidence is missing -- never "absent".
- Report the mirror: pages, files, bytes, and broken references (expect 0). List the route map, the API endpoints, the external hosts and the storage keys.
- Show the exact command or slice behind a surprising claim, so it can be re-run.
- Name what the client cannot reveal: the server behind `/api/*`, secrets, and gated pages.
- Hand back one folder: `<cwd>/<host>-clone/` (the verified mirror). Nothing else from `/tmp` is delivered.

## Checklist before delivering the folder

```sh
cd $D && uv run python - <<'PY'
import re, os, glob
missing = []
for f in glob.glob('site/**/*.html', recursive=True):
    base = os.path.dirname(f)
    for h in re.findall(r'(?:href|src)="([^"]+)"', open(f, errors='replace').read()):
        if h.startswith(('http', '//', 'mailto:', '#', 'data:', 'javascript:')):
            continue
        h = h.split('#')[0].split('?')[0]
        if h and not os.path.exists(os.path.normpath(os.path.join(base, h))):
            missing.append((f, h))
print('missing refs:', len(missing)); [print(' ', m) for m in missing[:20]]
PY
```

Then serve it offline once to be sure:
```sh
cd $D/site && (python3 -m http.server 8765 >/dev/null 2>&1 &) ; sleep 1
for p in $(find . -name '*.html' | head -5 | sed 's#^\./##'); do echo "$p -> $(curl -s -o /dev/null -w '%{http_code}' http://localhost:8765/$p)"; done
pkill -f 'http.server 8765'
```

Copy out only when every reference resolves:
```sh
cp -r $D/site "$OLDPWD/${H}-clone" && echo "delivered: ${H}-clone/"
```

## Traps

- **`rg -ho` is not `-h -o`.** It parses as help + `-o` and prints nothing useful. Use `rg -o --no-filename`.
- **`wget --convert-links` rewrites URLs.** Pages are no longer byte-identical to the live ones (assets still are). Compare assets with `cmp`, compare pages by title and structure, not bytes.
- **Dynamic chunks are not in the HTML.** An SPA's real pages are `import()`-ed from the entry bundle; read `__vite__mapDeps`/`import("./` or you miss half the site.
- **Source maps are usually stripped in prod.** Absence of `sourceMappingURL` is normal, not a failure; fall back to pretty-printing.
- **Hashed filenames mislead.** `index-CmNFFkxY.js` and `index-Dkr0h-MU.js` are different chunks, not versions. Group by content, not by name.
- **`python3 http.server` blocks.** Background it with `( ... &)` or the shell hangs; kill it with `pkill -f` when done.
- **zsh eats `==`.** In `[ ... ]`/`[[ ... ]]` comparisons and bare markers, use `=` or quote it.
- **A string that looks like a feature is a hint, not proof.** Find the call site before claiming behavior.
- **Fonts and images may be CDN-only.** A 404 in the mirror for a font is usually `--page-requisites` not following a CSS `@import`; check `url()` in CSS.

## Install (only on request)

`wget`, `curl`, `python3` and `rg` are expected present. Pretty-printers run through `npx` with no install: `npx -y prettier@3`, `npx -y js-beautify@1`. Optional HTML tidier: `brew install tidy-html5`. Browser probes only when asked: `npx monad-browser install` then `npx monad-browser open URL` (a global `npm i -g monad-browser` is faster than npx if used often).
