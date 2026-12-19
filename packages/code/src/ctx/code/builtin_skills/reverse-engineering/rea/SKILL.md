---
name: rea
description: >-
  Reverse engineer shipped software with plain local CLI tools, no MCP needed.
  Covers Electron/JS bundles, native Mach-O/ELF/PE, Go/Rust/.NET/Flutter/WASM
  binaries, APKs, SQLite, pcaps, firmware and websites. Use to explain how a
  feature works, extract versions/deps, compare builds, or rebuild a feature.
category: reverse-engineering
---

# rea: reverse engineering, fast path

You already know these tools. This file lists only the fastest command per target, and the traps that waste turns.

## The loop

1. **Route**: `file -b T` plus the magic bytes decides the row. Never read code before you know what kind of artifact you have.
2. **Inventory**: the cheapest complete listing (imports, exports, strings, `go version -m`, `jq package.json`).
3. **Slice**: one targeted window around a needle, never a whole file.
4. **Answer**: every asked item backed by evidence. Stop; do not re-verify what you already saw.

Aim for 2–4 tool calls: one batched recon call, one or two slices, then the answer.

## Rules

- **Work on a copy.** `cp -c` on APFS is instant. Extract into `$TMPDIR/re/<name>`; reuse an existing extraction instead of redoing it.
- **Never `cat` a big or minified file.** Slice it: `rg -o '.{0,200}NEEDLE.{0,200}' F | head`. Dump a disassembly once to a file, then grep that file.
- **`rg -uu` on extracted trees.** Plain `rg` skips hidden and ignored files, and bundlers hide code there (Electron: `.webpack/`, `.vite/`).
- **Batch independent probes into ONE shell call** with `;` and `echo '--- name'` markers. Quote the markers: zsh expands a bare `==x`. Cap every output with `head` or `-m`.
- **Evidence over guesses.** Mark each claim **seen** (with file:offset, symbol or string) or **inferred**. Something you did not find is **unknown**, not "absent". Static reading is not observed execution.
- **A missing tool is not a blocker.** Use the fallback in the same row, or ask before `brew install <x>`.

## First move: paste and run

Native (Mach-O):
```sh
T=./bin; D=$TMPDIR/re/$(basename $T); mkdir -p $D; file $T; lipo -info $T; otool -L $T
echo '--- EXPORTS'; nm -gU $T | head -150
echo '--- IMPORTS'; nm -u $T | rg -v '^__Z|napi_' | tr '\n' ' '; echo
echo '--- STRINGS'; strings -a -n 6 $T | rg -v '^[_$.]' | head -400
otool -tV $T > $D/dis.txt
echo '--- FUNCS'; rg '^[_a-zA-Z].*:$' $D/dis.txt | rg -v '^_?_?Z?N?St3' | head -150
```
Then read one function: `awk '/^FUNC_LABEL:$/{p=1;next} p&&/^[_a-zA-Z].*:$/{exit} p' $D/dis.txt | rg 'bl|b\.|cmp|literal|mov\s+w2'`.

Electron:
```sh
A=./app.asar; X=$TMPDIR/re/asar; rm -rf $X
npx -y @electron/asar extract $A $X && jq '{name,version,main}' $X/package.json
find $X -path '*/node_modules' -prune -o -type f \( -name '*.js' -o -name '*.node' \) -print | head -60
ls ${A}.unpacked/node_modules 2>/dev/null
rg -uu -l --glob '!node_modules' 'exposeInMainWorld' $X
```
Then slice a needle across the bundle: `rg -uu -o --glob '!node_modules' '.{0,250}NEEDLE.{0,250}' $X | head -20`.

Go: `go version -m T` alone usually answers the question.

## Router

| Target (detect) | Fastest path |
|---|---|
| Electron app (`*.app/Contents/Resources/app.asar`) | `npx -y @electron/asar extract app.asar X` (also see `app.asar.unpacked/` for `.node` addons). Entry: `jq .main X/package.json`. Surface: `rg -n -o '.{0,120}(ipcMain\.(handle|handleOnce|on|once)|ipcRenderer\.(invoke|send|sendSync|on)|contextBridge\.exposeIn(Main|Isolated)World|webPreferences|preload:|nodeIntegration|contextIsolation|sandbox|\.node\b).{0,160}' -uu X --glob '!node_modules'`. App-specific IPC wrappers hide channels, so also: `rg -uu -o '"[a-z]+:[a-z0-9:-]+"' X/<main> \| sort -u`. Fuses: `npx -y @electron/fuses read --app A.app`. |
| Web bundle / minified JS | Find `sourceMappingURL`. If the map has `sourcesContent`, dump the sources: `jq -r '.sources[]'`. Webpack: grep module ids, then slice around the hit. Pretty-print: `npx -y prettier --parser babel F > F.pretty.js`, then read line ranges. |
| Hermes / bytenode / V8 snapshot | Hermes magic is `c6 1f bc 03` (`index.android.bundle`): `hermes-dec` / `hbc-decompiler`. `.jsc` (bytenode) cannot be decompiled: use strings and runtime hooks. |
| Mach-O (`file`: Mach-O) | `lipo -info` (thin first: `lipo -thin arm64 -o T1 T`). Then `otool -L` (libs); `xcrun dyld_info -exports -imports`; `nm -gU` (exports) / `nm -u` (imports = capability map); `strings -a -n 6`; `otool -l \| rg -A3 'LC_(RPATH\|BUILD_VERSION)'`; `codesign -d --entitlements :- T`; `otool -ov` (ObjC classes/methods); `xcrun swift-demangle --compact`. |
| Native code logic | `otool -tV T > $D/dis.txt` (or `llvm-objdump -d --no-show-raw-insn -C`). Find the function: `rg -n '^_?.*Name.*:$'`. Read the call/string trail: `awk '/^FUNC:/{p=1} p&&/^[_a-zA-Z].*:$/&&!/FUNC/{exit} p' dis.txt \| rg 'bl\|call\|literal\|cmp'`. otool labels literals and stubs inline, which is often enough. Pseudocode only when needed: `r2 -qc 'aaa; pdc @ sym.X' T` or Ghidra `analyzeHeadless`. |
| ELF / PE | `readelf -hlSW`, `readelf -dW` (NEEDED), `nm -D --defined-only`, `objdump -d -M intel`. PE: `objdump -x`, `pefile`/`wrestool` for resources. Hardening: `pwn checksec`. |
| Go (`__go_buildinfo`, `.go.buildinfo`) | `go version -m T`: toolchain, path, module, deps and build flags in one call. Without Go: `strings -a T \| rg -m1 -A200 'Go buildinf'`. Symbols survive stripping: `go tool nm T \| rg main\.`. |
| Rust | Deps (cargo-auditable): `cargo audit bin T`, or extract `.dep-v0` / `__DATA,.dep-v0` and zlib-inflate it. Compiler: `strings -a T \| rg -o '/rustc/[0-9a-f]{40}' \| sort -u`. Crates from paths: `strings -a T \| rg -o '[a-z0-9_-]+-[0-9]+\.[0-9]+\.[0-9]+/src' \| sort -u`. |
| .NET (`file`: Mono/.Net) | `ilspycmd -p -o X T.dll` (install: `dotnet tool install -g ilspycmd`), then `rg`. P/Invoke: `rg DllImport X`. NativeAOT/IL2CPP are native: use the native rows. |
| Android APK | `jadx -d X --show-bad-code a.apk` then `rg`. Manifest/resources only: `apktool d --no-src -o X a.apk`. Quick look: `unzip -l a.apk`. `lib/*/libflutter.so` means Flutter (Dart AOT: `blutter`); `libhermes.so` means React Native (Hermes row). |
| Flutter snapshot hash | In `libapp.so`, find magic `f5 f5 dc dc`; the 32 hex chars at +20 are the snapshot hash. Map it to a Dart version. |
| WASM | `wasm-objdump -x`, `wasm2wat`, `wasm-decompile` (WABT). |
| SQLite | Copy the db plus the `-wal` file if present. `sqlite3 'file:C?mode=ro' '.schema'`, then `SELECT * FROM t LIMIT 20`. |
| plist / nib / car | `plutil -p F`. Info.plist holds the bundle id, URL schemes and privacy strings. Asset catalogs: `assetutil --info Assets.car`. |
| pcap / HAR | `tshark -r C -q -z conv,tcp`; `tshark -r C -T fields -e dns.qry.name -e tls.handshake.extensions_server_name -e http.request.full_uri \| sort -u`. HAR: `jq -r '.log.entries[].request \| .method+" "+.url'`. |
| Firmware | `binwalk -e F` or `unblob -e X F`, then route each extracted binary through this table. |
| Website | `curl -sL URL` for the HTML and script srcs, then fetch the JS and slice it. For runtime behavior: headless browser with a network log (Playwright `page.on('request')`) or Chrome `--remote-debugging-port`. |
| Running app / runtime | macOS: `lldb -p PID`, `dtrace`/`fs_usage`/`log stream --predicate 'process=="X"'`. Electron main: `--inspect` (only if the RunAsNode/inspect fuses allow it). Android: `adb logcat`, `frida -U -f pkg -l hook.js`. |

## Speed patterns

- **Strings and imports first.** On a small binary, `nm -u` + `strings` + the export list usually answer "what does it do" with no disassembly.
- **Who uses a string**: get its address from `otool -tV` "literal pool for" comments, or `rg -n 'literal pool for: "X'`. The enclosing function label is the one above that line.
- **Read call sequences, not instructions.** A C++ name in a `bl` target already tells you the protocol (`getpeereid`, `write`, `std::hash`).
- **JS: go from the boundary inward** -- native call, then its caller class, then the IPC registration, then the renderer/preload.
- **Compare versions by inventory first**: diff `nm`, module lists and `go version -m` output before diffing any code.
- **Rebuilding**: write the minimal reimplementation, then test it against the original with the same inputs, expecting the same outputs.

## Answer format

- Lead with what the artifact is and does, then the answer to each asked question.
- Tag every claim **seen** (file:offset, symbol, string) or **inferred** (from names, imports, flow). Say **unknown** where evidence is missing -- never "absent".
- Show the exact command or slice behind a surprising claim, so it can be re-run.
- Say when static reading cannot settle it, and name the runtime probe that would.

## Traps

- A thin slice of a fat binary is still fat: `lipo -thin` first, or every tool reads every arch.
- Stripped is not empty: Go/Rust symbols, `main.`, crate paths and panic strings survive.
- A prompt or config string that looks like a feature is a hint, not proof: find the call site before claiming behavior.
- The `-wal` file holds recent SQLite rows; without it, the db looks stale.
- `.asar.unpacked` holds the `.node` addons; the asar alone looks pure JS.
- Pipe output through `head` on both sides of a `rg` when a needle could match thousands of times.

## Install (only on request)

`brew install jadx apktool radare2 binwalk wabt wireshark ghidra` · `npm i -g @electron/asar` · `dotnet tool install -g ilspycmd` · `cargo install cargo-audit`.
