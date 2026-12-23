// After a build: puts a .gz and a .br copy next to every text file of the page. The panel's server (aiohttp) sends the
// smallest one the browser can read.
import { readFileSync, readdirSync, writeFileSync } from "node:fs"
import { extname, join, resolve } from "node:path"
import { brotliCompressSync, gzipSync } from "node:zlib"

const out = resolve(import.meta.dirname, "../../static")
for (const name of readdirSync(out, { recursive: true })) {
  if (![".js", ".css", ".html", ".svg", ".json"].includes(extname(name))) continue
  const file = join(out, name)
  const data = readFileSync(file)
  if (data.length < 1024) continue
  writeFileSync(`${file}.gz`, gzipSync(data, { level: 9 }))
  writeFileSync(`${file}.br`, brotliCompressSync(data))
}
