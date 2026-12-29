/* Smoke локализации. Из корня репозитория с установленными зависимостями Вахты:
 *   npm install --prefix build/l10n playwright
 *   node tools/check_ui.cjs             — все языки
 *   node tools/check_ui.cjs ru es-MX    — выборочно
 * По умолчанию нужен Chrome. Для Edge укажите VAHTA_BROWSER=msedge.
 * Отчёт и снимки проблемных экранов остаются в build/l10n/qa.
 * Для дополнительных снимков укажите VAHTA_UI_SAMPLES=1180-set-es-MX,900-games-de.
 */
"use strict";

const assert = require("node:assert/strict");
const { spawn, execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { once } = require("node:events");
const { chromium } = require("../build/l10n/node_modules/playwright");

const root = path.resolve(__dirname, "..");
const out = path.join(root, "build", "l10n", "qa");
const samples = new Set((process.env.VAHTA_UI_SAMPLES || "").split(","));
const venv = path.join(root, "env", "Scripts", "python.exe");
const python = process.env.VAHTA_PYTHON || (fs.existsSync(venv) ? venv : "python");
const opts = { cwd: root, windowsHide: true };
const codes = JSON.parse(execFileSync(python, ["-c",
  "from vahta import i18n; import json; print(json.dumps(list(i18n.LANGS)))"], opts));
const langs = process.argv.length > 2 ? process.argv.slice(2) : codes;
const loadLocale = code => JSON.parse(fs.readFileSync(path.join(root, "vahta", "static", "locales", code + ".json"), "utf8"));
const english = Object.keys(loadLocale("en"));
for (const code of langs) {
  assert(codes.includes(code), "Unknown language code " + code);
  const words = loadLocale(code);
  assert.deepEqual(english.filter(k => !words[k]), [], code + " requires the English fallback");
}
const screens = {
  now: "#nowBody .pill.live", sched: "#schedBody .gr", games: "#wlList .wr",
  cat: "#catBody .gr", inv: "#invBody .gr", set: "select#langPick",
};
const results = [];

// Проверяем внутренние размеры панелей, а не только горизонтальный скролл страницы.
// В таблицах допустим собственный скролл, в именах игр — явно заданное многоточие.
function measure(lang) {
  const root = document.querySelector("#wiz") || document.body;
  const problems = new Set();
  const broken = /\$\{|\{\w+\}|\b(?:undefined|NaN)\b|\[object Object\]|�/;
  const inspect = text => {
    const s = text?.trim();
    if (s && (broken.test(s) || (lang !== "ru" && /[а-яё]/i.test(s)))) {
      problems.add("Unexpected text: " + s.slice(0, 110));
    }
  };
  inspect(document.title);
  if (document.documentElement.scrollWidth > innerWidth + 2) {
    problems.add("Page exceeds viewport width by " + (document.documentElement.scrollWidth - innerWidth) + "px");
  }
  for (const el of root.querySelectorAll("*")) {
    if (!el.getClientRects().length || el.closest("select, svg")) continue;
    for (const node of el.childNodes) if (node.nodeType === Node.TEXT_NODE) inspect(node.data);
    for (const name of ["title", "aria-label", "placeholder"]) inspect(el.getAttribute(name));
    if (!el.clientWidth || el.matches("input, .art, .track, .bar2")) continue;
    const dx = el.scrollWidth - el.clientWidth;
    const dy = el.scrollHeight - el.clientHeight;
    if (dx <= 2 && dy <= 2) continue;
    const css = getComputedStyle(el);
    const label = node => node.id ? "#" + node.id : node.localName + (node.className ? "." + Array.from(node.classList).join(".") : "");
    const id = label(el.parentElement) + " > " + label(el);
    if (dx > 2 && css.textOverflow !== "ellipsis" &&
        (!/^(auto|scroll)$/.test(css.overflowX) || el.matches(".side-nav,.work,.rail,.wiz-body"))) {
      problems.add(id + " overflows horizontally by " + dx + "px");
    }
    if (dy > 2 && el.matches("button,.statusbar,.wiz-top,.wiz-foot,.nav-item")) {
      problems.add(id + " overflows vertically by " + dy + "px");
    }
  }
  return Array.from(problems);
}

async function selectLanguage(page, selector, lang) {
  const picker = page.locator(selector);
  await picker.waitFor();
  const values = await picker.locator("option").evaluateAll(nodes => nodes.map(n => n.value));
  assert.deepEqual(values.sort(), [...codes].sort());
  assert.notEqual(await picker.inputValue(), lang);
  const [posted] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith("/api/settings") &&
      r.request().method() === "POST" && r.request().postDataJSON()?.lang === lang),
    picker.selectOption(lang),
  ]);
  assert.ok(posted.ok());
  await page.locator('html[lang="' + lang + '"] #stFarm').waitFor();
  const settings = await (await page.request.get("/api/settings")).json();
  const live = await (await page.request.get("/api/now")).json();
  assert.equal(settings.lang, lang);
  assert.equal(live.shell.lang, lang);
  assert.equal(live.note_key, "service.live");
}

async function check(context, width, lang, origin) {
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const result = { width, lang, checked: [], errors: [] };
  results.push(result);
  let current = "start";
  const fail = error => result.errors.push({ screen: current, error: String(error) });
  page.on("pageerror", fail);
  page.on("console", msg => { if (msg.type() === "error") fail(msg.text()); });
  page.on("response", r => { if (r.status() >= 400) fail(r.status() + " " + r.url()); });
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === origin) return route.continue();
    fail("Request outside the preview origin: " + url.origin);
    return route.abort();
  });
  const inspect = async () => {
    result.checked.push(current);
    const problems = await page.evaluate(measure, lang);
    const sample = [width, current, lang].join("-");
    if (samples.has(sample)) {
      await page.screenshot({ path: path.join(out + "-samples", sample + ".png"), animations: "disabled" });
    }
    if (problems.length) {
      for (const problem of problems) fail(problem);
      const file = width + "-" + current + ".png";
      if (!results.some(r => r.shots?.includes(file))) {
        (result.shots ||= []).push(file);
        await page.screenshot({ path: path.join(out, file), animations: "disabled" });
      }
    }
  };
  try {
    const other = lang === "ru" ? "en" : "ru";
    const init = await page.request.post("/api/settings", { data: { lang: other, onboarded: false } });
    assert.ok(init.ok());
    await page.goto("/");
    current = "wizLang";
    await selectLanguage(page, "select#wizLang", lang);
    for (let step = 1; step <= 4; step++) {
      current = "wizard" + step;
      await page.locator(".wiz-steps i.now:nth-child(" + step + ")").waitFor();
      if (step === 2) await page.locator("#wizTakeAll").waitFor();
      assert.equal(await page.locator("#wizLang").inputValue(), lang);
      await inspect();
      await page.locator("#wizNext").click();
    }
    await page.locator("#wiz").waitFor({ state: "detached" });
    for (const [tab, selector] of Object.entries(screens)) {
      current = tab;
      if (tab !== "now") await page.locator('[role=tab][data-p="' + tab + '"]').click();
      await page.locator(selector).first().waitFor();
      assert.equal(await page.locator('[role=tab][aria-selected=true]').getAttribute("data-p"), tab);
      await inspect();
    }
    current = "langPick";
    assert.equal(await page.locator("#langPick").inputValue(), lang);
    await selectLanguage(page, "select#langPick", other);
    await page.locator(screens.set).waitFor();
    assert.equal(await page.locator("#langPick").inputValue(), other);
    assert.equal(await page.locator("#wiz").count(), 0);
    if (width === 390) {
      current = "login";
      await page.request.post("/api/settings", { data: { lang } });
      await page.goto("/auth/login");
      assert.equal(await page.locator("html").getAttribute("lang"), lang);
      assert.ok(await page.locator("#login").evaluate(form => typeof form.onsubmit === "function"));
      await inspect();
    }
  } catch (error) {
    fail(error);
  } finally {
    await page.close();
    console.log(width, lang, result.checked.length, "screens,", result.errors.length, "issues");
  }
}

// На каждый размер своё превью и состояние языка. Порт выбирает ОС.
async function run(browser, width, height) {
  const args = ["-X", "utf8", "tools/preview.py", "--serve", "--port", "0"];
  if (width === 390) args.push("--server-mode");
  const child = spawn(python, args, { ...opts, stdio: ["ignore", "pipe", "inherit"] });
  let context;
  try {
    const url = await Promise.race([
      once(child.stdout, "data").then(([buf]) => new URL(buf.toString().trim())),
      once(child, "exit").then(() => { throw new Error("Preview server failed to start"); }),
    ]);
    assert.equal(url.hostname, "127.0.0.1");
    context = await browser.newContext({ baseURL: url.origin, viewport: { width, height },
      colorScheme: width === 900 ? "light" : "dark", reducedMotion: "reduce", serviceWorkers: "block" });
    // На десктопе учитываем место, которое в WebView занимает заголовок окна.
    if (width !== 390) await context.addInitScript(() => {
      addEventListener("DOMContentLoaded", () => {
        window.pywebview = { api: { is_maximized: async () => false, set_frame_colors: () => {} } };
        dispatchEvent(new Event("pywebviewready"));
      });
    });
    // Часы выставляем на начало выдуманной смены из preview.py.
    await context.clock.setFixedTime(new Date("2026-07-29T21:50:00+03:00"));
    for (const lang of langs) await check(context, width, lang, url.origin);
  } finally {
    child.kill();
    await context?.close();
  }
}

async function main() {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch({ channel: process.env.VAHTA_BROWSER || "chrome", headless: true });
  try {
    const runs = await Promise.allSettled([[1180, 820], [900, 620], [390, 844]].map(size => run(browser, ...size)));
    for (const r of runs) if (r.status === "rejected") throw r.reason;
  } finally {
    await browser.close();
    fs.writeFileSync(path.join(out, "report.json"), JSON.stringify(results, null, 2));
  }
  const errors = results.filter(r => r.errors.length);
  console.log(errors.length, "of", results.length, "checks failed. Report saved to", out);
  if (errors.length) process.exitCode = 1;
}
main().catch(error => { console.error(error); process.exitCode = 1; });
