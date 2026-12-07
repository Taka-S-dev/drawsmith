// Draws Mermaid diagrams with mermaid-cli, starting the browser once for all of them.
//
// Usage: node _mermaid_runner.mjs job.json
// job.json: { home, browser, fonts, timeout_ms, png_target_width, png_scale_range, result,
//             jobs: [{ source, out_base, formats }] }
// Writes to `result`: [{ outputs, errors: [{line, message}], warnings }], one per job.

import fs from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const job = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const require = createRequire(job.home + "/package.json");
const load = async (name) => import(pathToFileURL(require.resolve(name)).href);

const { renderMermaid } = await load("@mermaid-js/mermaid-cli");
const puppeteer = (await load("puppeteer")).default;

const fontFamily = [...job.fonts.map((f) => `"${f}"`), "sans-serif"].join(", ");
const mermaidConfig = {
  theme: job.theme,
  // strict: no scripts or click handlers in the drawing.
  securityLevel: "strict",
  fontFamily,
  themeVariables: { ...(job.theme_variables ?? {}), fontFamily },
  // Plain SVG text instead of HTML inside <foreignObject>, which most tools other
  // than browsers drop when they open the SVG.
  htmlLabels: false,
  // Mermaid's own wrapping of SVG text misjudges the width of Japanese and
  // breaks words apart ("図形（.shapes.j / son）"). Lines break only where the
  // source says so (<br>).
  markdownAutoWrap: false,
  flowchart: { htmlLabels: false, wrappingWidth: 2000 },
  // A line's label sits on its line. Mermaid's own background for it is half
  // transparent, so the line showed through the text ("い|いえ"): a solid one hides it.
  themeCSS: ".edgeLabel rect { opacity: 1 !important; fill: #FFFFFF !important; }",
};

function withTimeout(promise, ms) {
  let timer;
  const limit = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`時間の上限（${ms / 1000} 秒）を超えたので止めた`)), ms);
  });
  return Promise.race([promise, limit]).finally(() => clearTimeout(timer));
}

// Before it parses, Mermaid removes, in this order: the front matter (--- ... ---),
// the %%{...}%% directive lines, and then the blank lines left at the start. It
// counts lines in what remains. This lists, for each line it counts, the line of
// the file it came from.
function parsedLines(text) {
  const lines = text.split(/\r?\n/);
  let start = 0;
  if (/^---\s*$/.test(lines[0] ?? "")) {
    let j = 1;
    while (j < lines.length && !/^---\s*$/.test(lines[j])) j++;
    if (j < lines.length) start = j + 1;
  }
  const kept = [];
  for (let i = start; i < lines.length; i++) {
    if (/^\s*%%\{.*\}%%\s*$/.test(lines[i])) continue;
    kept.push(i + 1);
  }
  while (kept.length && lines[kept[0] - 1].trim() === "") kept.shift();
  return kept;
}

// "Parse error on line 3:\n...context\n----^\nExpecting 'x', got 'y'\n  stack..." -> {line, message}
function describe(error, definition) {
  const found = describeRaw(error);
  if (found.line !== null && definition !== undefined) {
    const map = parsedLines(definition);
    // Past the end of the input (an unclosed bracket found only at the end):
    // the last line it counted is the nearest real line.
    found.line = map[found.line - 1] ?? map[map.length - 1] ?? found.line;
    const hint = explain(error, definition, found.line);
    if (hint) Object.assign(found, hint);
  }
  return found;
}

// Parser token names for the closing half of a node shape or an edge label.
const CLOSERS = {
  SQE: "]",
  PE: ")",
  DIAMOND_STOP: "}",
  STADIUMEND: "])",
  SUBROUTINEEND: "]]",
  CYLINDEREND: ")]",
  DOUBLECIRCLEEND: ")))",
  TRAPEND: "/]",
  INVTRAPEND: "\\]",
  PIPE: "|",
};
const PAIRS = { "[": "]", "{": "}", "(": ")" };

function tokenName(token) {
  if (token === "NEWLINE") return "行の終わり";
  if (token === "EOF" || token === "1") return "ファイルの終わり";
  if (token === "SQS") return "「[」";
  return `「${token}」`;
}

// The first bracket (or edge label "|") left open on a line, outside quotes.
function unclosedOn(line) {
  const stack = [];
  let quoted = false;
  let pipes = 0;
  for (const ch of line) {
    if (ch === '"') quoted = !quoted;
    if (quoted) continue;
    if (PAIRS[ch]) stack.push(ch);
    else if (Object.values(PAIRS).includes(ch) && stack.length && PAIRS[stack[stack.length - 1]] === ch) stack.pop();
    else if (ch === "|") pipes++;
  }
  if (stack.length) return stack[0];
  if (pipes % 2 === 1) return "|";
  return null;
}

// Turn "Expecting 'SQE', 'DIAMOND_STOP', ..., got 'SQS'" into what to fix and where.
// The parser reports where it noticed, which for a missing closer is a later line
// (or past the end of the file); the line that left the bracket open is the one to fix.
function explain(error, definition, reportedLine) {
  const text = String(error?.message ?? error);
  const m = text.match(/Expecting (.+), got '([^']*)'/);
  if (!m) return null;
  const expected = [...m[1].matchAll(/'([^']*)'/g)].map((x) => x[1]);
  const got = tokenName(m[2]);
  const short = `解析器: ${expected.slice(0, 3).join(", ")}${expected.length > 3 ? " など" : ""} が来るはずの所に ${got} が来た`;
  const lines = definition.split(/\r?\n/);
  if (expected.some((t) => CLOSERS[t])) {
    for (let n = Math.min(reportedLine, lines.length); n >= 1; n--) {
      const open = unclosedOn(lines[n - 1]);
      if (open) {
        const close = open === "|" ? "|" : PAIRS[open];
        const what = open === "|" ? "矢印のラベルを始めた「|」" : `「${open}」`;
        return { line: n, message: `書き方の誤り: ${what}が閉じていない（対になる「${close}」がない）。${short}` };
      }
    }
  }
  if (m[2] === "NEWLINE" || m[2] === "EOF" || m[2] === "1") {
    return { message: `書き方の誤り: 行が途中で終わっている（${got}が来た。続きを書くか、行を消す）。${short}` };
  }
  return { message: `書き方の誤り: ${got} はここに書けない。${short}` };
}

function describeRaw(error) {
  const text = String(error?.message ?? error);
  const lines = text.split("\n").map((l) => l.trimEnd());
  if (/EncodingError|source image cannot be decoded/i.test(text)) {
    return { line: null, message: "外の画像は読めない（ネットにつながずに描くため）。画像を使わない形にする" };
  }
  const match = text.match(/on line (\d+)/i);
  const expecting = lines.find((l) => /^Expecting /.test(l));
  let message;
  if (match && expecting) {
    const context = lines[1]?.replace(/^\.\.\./, "").trim();
    message = `書き方の誤り: ${expecting}${context ? `（${context}）` : ""}`;
  } else {
    message = lines.filter((l) => l && !/^\s*at |^\S+ \(https?:/.test(l)).slice(0, 2).join(" / ");
  }
  return { line: match ? Number(match[1]) : null, message };
}

function svgWidth(svg) {
  const viewBox = svg.match(/viewBox="[\d.\-]+ [\d.\-]+ ([\d.]+) [\d.]+"/);
  return viewBox ? Number(viewBox[1]) : 0;
}

const results = [];
let browser;
try {
  browser = await puppeteer.launch({
    headless: true,
    // No network at all: mermaid-cli serves its own files through request
    // interception, so nothing a diagram names (an image URL, say) can be fetched.
    args: job.browser_args,
    ...(job.browser ? { executablePath: job.browser } : {}),
  });
} catch (error) {
  const message = `ブラウザを起動できない（${String(error?.message ?? error).split("\n")[0]}）`;
  for (const _ of job.jobs) results.push({ outputs: [], errors: [{ line: null, message }], warnings: [] });
}

if (browser) {
  for (const item of job.jobs) {
    const result = { outputs: [], errors: [], warnings: [] };
    results.push(result);
    let definition;
    try {
      definition = fs.readFileSync(item.source, "utf8");
      const svg = Buffer.from(
        (await withTimeout(renderMermaid(browser, definition, "svg", { mermaidConfig, backgroundColor: "white" }), job.timeout_ms)).data,
      );
      if (item.formats.includes("svg")) {
        const path = `${item.out_base}.svg`;
        fs.writeFileSync(path, svg);
        result.outputs.push(path);
      }
      if (item.formats.includes("png")) {
        const width = svgWidth(svg.toString("utf8"));
        const [low, high] = job.png_scale_range;
        const scale = width > 0 ? Math.max(low, Math.min(high, job.png_target_width / width)) : low;
        // The page as wide as the figure: Mermaid fits its SVG to the page width
        // (useMaxWidth), so an 800 px page drew a 2800 px state diagram 784 px
        // wide, its text too small to read.
        const pageWidth = Math.max(800, Math.ceil(width) + 16);
        const png = await withTimeout(
          renderMermaid(browser, definition, "png", {
            mermaidConfig,
            backgroundColor: "white",
            viewport: { width: pageWidth, height: 600, deviceScaleFactor: scale },
          }),
          job.timeout_ms,
        );
        const path = `${item.out_base}.png`;
        fs.writeFileSync(path, Buffer.from(png.data));
        result.outputs.push(path);
      }
    } catch (error) {
      result.errors.push(describe(error, definition));
    }
  }
  await browser.close();
}

fs.writeFileSync(job.result, JSON.stringify(results), "utf8");
