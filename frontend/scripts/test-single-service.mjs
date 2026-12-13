import { spawn } from "node:child_process";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(frontendRoot, "..");
const supervisorPath = path.join(frontendRoot, "scripts", "run-single-service.mjs");
const backendPort = 8000;
const shutdownSignal = process.platform === "win32" ? "SIGINT" : "SIGTERM";
const crashTarget = process.argv.find(arg => arg.startsWith("--crash-child="))?.split("=")[1];
if (crashTarget && !["FastAPI", "Next.js"].includes(crashTarget)) throw new Error("Invalid crash-test child name.");

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close((error) => error ? reject(error) : resolve(port));
    });
  });
}

function isPortFree(port) {
  return new Promise((resolve) => {
    const socket = net.connect({ host: "127.0.0.1", port });
    socket.once("connect", () => { socket.destroy(); resolve(false); });
    socket.once("error", () => resolve(true));
  });
}

async function waitForResponse(url, child, output, timeoutMs = 45_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`Single-service supervisor exited with ${child.exitCode}.\n${output()}`);
    }
    try {
      return await fetch(url, { signal: AbortSignal.timeout(1500) });
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  }
  throw new Error(`Timed out waiting for ${url}.\n${output()}`);
}

async function expectOffline(url) {
  try {
    const response = await fetch(url, { signal: AbortSignal.timeout(800) });
    throw new Error(`${url} remained reachable with HTTP ${response.status} after shutdown.`);
  } catch (error) {
    if (error.message.includes("remained reachable")) throw error;
  }
}

if (!(await isPortFree(backendPort))) {
  console.error(`NOT_TESTED: Internal backend port ${backendPort} is already in use.`);
  process.exit(2);
}

const renderPort = await freePort();
const safeEnv = { ...process.env };
for (const name of Object.keys(safeEnv)) {
  if (/(?:API_KEY|ACCESS_KEY|SECRET|PASSWORD|TOKEN|CREDENTIAL|DATABASE_URL)/i.test(name)) safeEnv[name] = "";
}
delete safeEnv.API_INTERNAL_URL;
delete safeEnv.SINGLE_SERVICE_MODE;
Object.assign(safeEnv, {
  APP_ENV: "production",
  SYSTEM_DIAGNOSTICS_TOKEN: "local-test-only-diagnostics-token-32-characters",
  CORS_ORIGINS: "",
  DATABASE_URL: "",
  MATCH_PROVIDER: "",
  PROVIDER_NAME: "",
  PROVIDER_BASE_URL: "",
  PROVIDER_API_KEY: "",
  PROVIDER_API_TOKEN: "",
  SPORTMONKS_API_TOKEN: "",
  ENABLED_LEAGUES: "",
  ENABLED_SEASONS: "",
  R2_ENDPOINT: "",
  R2_ACCESS_KEY_ID: "",
  R2_SECRET_ACCESS_KEY: "",
  R2_BUCKET: "",
  AI_PROVIDER: "",
  AI_API_KEY: "",
  GROQ_API_KEY: "",
  GROQ_MODEL: "",
  TELEGRAM_BOT_TOKEN: "",
  TELEGRAM_CHAT_ID: "",
  AUTO_RETENTION_DELETE_ENABLED: "true",
  OPERATIONAL_DELETE_ENABLED: "true",
  ES_EN_R2_ONE_SHOT_APPROVAL: "ARCHIVE_ES_EN_2024_2027_R2_ONLY",
  BACKEND_PORT: String(backendPort),
  PORT: String(renderPort),
  NODE_ENV: "production",
  NEXT_TELEMETRY_DISABLED: "1",
});

const python = process.env.PYTHON_EXECUTABLE || (process.platform === "win32" ? "python" : "python3");
safeEnv.PYTHON_EXECUTABLE = python;
const child = spawn(process.execPath, [supervisorPath], {
  cwd: repoRoot,
  env: safeEnv,
  stdio: ["ignore", "pipe", "pipe"],
  windowsHide: true,
});
let logs = "";
const appendLog = (chunk) => { logs = (logs + chunk.toString()).slice(-12_000); };
child.stdout.on("data", appendLog);
child.stderr.on("data", appendLog);

function stopOwnedChild(name) {
  const started = [...logs.matchAll(/(FastAPI|Next\.js) process started \(pid=(\d+)\)\./g)].find(match => match[1] === name);
  if (!started) throw new Error(`No owned ${name} PID was reported.`);
  try { process.kill(Number(started[2]), "SIGKILL"); } catch (error) { if (error.code !== "ESRCH") throw error; }
}

let failed = false;
try {
  const origin = `http://127.0.0.1:${renderPort}`;
  const home = await waitForResponse(new URL("/", origin), child, () => logs);
  if (!home.ok) throw new Error(`Next.js root returned HTTP ${home.status}.`);
  const html = await home.text();
  if (!html.toLowerCase().includes("<!doctype html")) throw new Error("Next.js root did not return an HTML document.");
  const expectedHome = html.includes("Maç Analizleri")
    ? ["Maç Analizleri", "Platforma gir", "Oran Analizi", "Piyasa verisi mevcut değil"]
    : ["Genel Bakış", "Eklenen 7 lig", "AI Tahminleri", "BUGÜN SQL MAÇLARI", "MODEL İSABETİ"];
  for (const text of expectedHome) {
    if (!html.includes(text)) throw new Error(`Home is missing football content: ${text}`);
  }
  for (const text of ["Altyapı sağlığı", "Aktivite ve veri büyümesi", "System Health", "PostgreSQL kullanımı"]) {
    if (html.includes(text)) throw new Error(`Technical panel remains on the football home: ${text}`);
  }
  const staticAsset = [...html.matchAll(/(?:src|href)="([^"]*\/_next\/static\/[^"]+)"/g)]
    .map((match) => match[1])[0];
  if (!staticAsset) throw new Error("Next.js root did not reference a standalone static asset.");
  const staticResponse = await fetch(new URL(staticAsset, origin), { signal: AbortSignal.timeout(5000) });
  if (!staticResponse.ok) throw new Error(`Next.js static asset returned HTTP ${staticResponse.status}.`);

  const liveResponse = await fetch(new URL("/health/live", origin), { signal: AbortSignal.timeout(5000) });
  if (!liveResponse.ok || (await liveResponse.json()).status !== "ok") {
    throw new Error("The public liveness route did not reach FastAPI successfully.");
  }
  const readyResponse = await fetch(new URL("/health/ready", origin), { signal: AbortSignal.timeout(5000) });
  const ready = await readyResponse.json();
  if (!readyResponse.ok || ready.status !== "ok" || ready.scope !== "web_api_transport" || ready.dependencies !== "not_checked") {
    throw new Error("Bounded public readiness must reflect the colocated web/API transport.");
  }
  const writeResponse = await fetch(new URL("/api/v1/scanner/run", origin), {
    method: "POST",
    signal: AbortSignal.timeout(5000),
  });
  if (writeResponse.status !== 405 || (await writeResponse.json()).detail !== "READ_ONLY_BETA") {
    throw new Error("The web process must reject mutation requests before running a handler.");
  }
  if (logs.includes("ES_EN_R2_ARCHIVE_ONE_SHOT_STARTED")) {
    throw new Error("The web supervisor started the optional archive job.");
  }
  const archiveResponse = await fetch(new URL("/api/v1/archive/r2/daily-fixtures?day=2026-12-05", origin), {
    signal: AbortSignal.timeout(5000),
  });
  const archive = await archiveResponse.json();
  if (archiveResponse.status !== 503 || !["R2_DAILY_UNAVAILABLE", "ALL_R2_DAILY_SOURCES_UNAVAILABLE"].includes(archive.detail)) {
    throw new Error("An unavailable archive must return a bounded 503 with a safe error.");
  }

  if (crashTarget) {
    const closed = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Supervisor did not stop after a child crash.")), 30_000);
      child.once("close", () => { clearTimeout(timer); resolve(); });
    });
    stopOwnedChild(crashTarget);
    await closed;
    if (!child.exitCode) throw new Error("Unexpected child termination must fail the supervisor.");
    await expectOffline(new URL("/", origin));
    await expectOffline(`http://127.0.0.1:${backendPort}/health/live`);
    console.log(`PASS: ${crashTarget} termination stops both listeners and fails the supervisor.`);
  } else {

  const apiResponse = await fetch(new URL("/api/v1/health", origin), { signal: AbortSignal.timeout(10_000) });
  if (!apiResponse.ok) throw new Error(`The API rewrite returned HTTP ${apiResponse.status}.`);
  const diagnostics = await apiResponse.json();
  if (!("database" in diagnostics) || !("provider" in diagnostics) || !diagnostics.services) {
    throw new Error("The API rewrite did not return the FastAPI diagnostics schema.");
  }
  if (diagnostics.database !== "DISABLED_R2_ONLY" || diagnostics.storage_mode !== "R2_ONLY") {
    throw new Error("Smoke test did not isolate the database configuration as intended.");
  }
  const systemResponse = await fetch(new URL("/system", origin));
  const systemHtml = await systemResponse.text();
  if (!systemResponse.ok || /type=["']password["']|diagnostics-token|SYSTEM_DIAGNOSTICS_TOKEN/.test(systemHtml)) {
    throw new Error("System page must be public and contain no diagnostics password form.");
  }
  const adminResponse = await fetch(new URL("/api/v1/system/connections", origin), {method:"POST"});
  if (adminResponse.status !== 405) throw new Error("The beta must block the detailed diagnostics POST.");
  for (const key of ["inventory", "current_revisions", "expected_revisions", "target_fingerprint", "error_family", "error_category"]) {
    if (JSON.stringify(diagnostics).includes(`"${key}"`)) throw new Error("Public health leaked diagnostic details.");
  }
  const odds = await fetch(new URL("/odds", origin), {redirect: "manual"});
  if (odds.status === 307) {
    for (const [source, target] of Object.entries({
      odds: "/oran-analizi", performance: "/performans", matches: "/mac-merkezi",
      analysis: "/mac-analisti", archive: "/arsiv", system: "/sistem", lessons: "/model",
    })) {
      const response = await fetch(new URL("/" + source, origin), {redirect: "manual"});
      if (response.status !== 307 || response.headers.get("location") !== target)
        throw Error("Invalid V0 redirect for " + source);
      const view = await fetch(new URL(target, origin));
      if (!view.ok || !(await view.text()).includes("MAÇ ANALİSTİ")) throw Error("Invalid V0 page " + target);
    }
    console.log("PASS: R2-only V0 views and redirects.");
  } else {
  // Exercise real production route rendering and permanent legacy redirects.
  for (const [source, destination] of Object.entries({
    odds: "/matches?tab=odds", coupons: "/predictions?tab=coupons", performance: "/analysis",
    lessons: "/analysis?tab=lessons", storage: "/archive?tab=storage", system: "/management", settings: "/management?tab=settings",
  })) {
    const response = await fetch(new URL(`/${source}`, origin), { redirect: "manual" });
    if (response.status !== 308 || response.headers.get("location") !== destination) {
      throw new Error(`Legacy /${source} did not redirect permanently to ${destination}.`);
    }
  }
  for (const [route, heading] of [
    ["/matches", "Maç Merkezi tek ekranda."], ["/matches?tab=odds", "Oran analizi"],
    ["/matches/test-only-id", "Maç Analiz Detayı"],
    ["/predictions", "AI Tahminleri şeffaf biçimde."], ["/predictions?tab=coupons", "Kuponlar"],
    ["/analysis", "Maç analizi"], ["/analysis?tab=lessons", "Eğitim merkezi"],
    ["/archive", "Geçmiş maçlar tek arşivde."], ["/archive?tab=storage", "Veri deposu"],
    ["/management", "Sistem durumu"], ["/management?tab=settings", "Ayarlar"],
    ["/analysis?tab=unknown", "Maç analizi"],
  ]) {
    const response = await fetch(new URL(route, origin));
    const content = await response.text();
    const headings = [...content.matchAll(/<h1[^>]*>(.*?)<\/h1>/gs)]
      .map(item => item[1].replace(/<[^>]+>/g, "").replace(/&amp;/g, "&"));
    if (!response.ok || !headings.includes(heading) || !content.includes('class="section-tabs"')) {
      throw new Error(`Section ${route} did not render its original feature and tabs.`);
    }
    const navigation = content.split('aria-label="Ana menü"')[1]?.split("</nav>")[0];
    if ((navigation?.match(/<a /g) ?? []).length !== 5) throw new Error("Primary menu must contain exactly five destinations.");
  }
  console.log("PASS: Seven legacy redirects, twelve section views, and five primary navigation entries.");
  }
  const shutdownNote = process.platform === "win32"
    ? "Windows signal-handler semantics NOT_TESTED"
    : "SIGTERM graceful shutdown verified";
  console.log(`PASS: Next.js standalone server on PORT=${renderPort}; /health/live and /api/v1/health reached FastAPI through rewrites; ${shutdownNote}.`);
  }
} catch (error) {
  failed = true;
  console.error(`FAIL: ${error.message}`);
} finally {
  if (child.exitCode === null) {
    // Windows kill() does not emulate POSIX graceful signal handlers. Explicitly
    // clean up our own logged child PIDs before stopping the test parent there.
    if (process.platform === "win32") {
      for (const name of ["FastAPI", "Next.js"]) {
        try { stopOwnedChild(name); } catch { /* startup may have failed before spawn */ }
      }
    }
    child.kill(shutdownSignal);
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, 15_000);
      child.once("close", () => { clearTimeout(timer); resolve(); });
    });
  }
  if (child.exitCode === null && child.signalCode === null) {
    child.kill("SIGKILL");
    failed = true;
    console.error(`FAIL: single-service supervisor did not stop after ${shutdownSignal}.`);
  } else if (!crashTarget && process.platform !== "win32" && child.exitCode !== 0) {
    if (process.platform !== "win32" || child.signalCode !== shutdownSignal) {
      failed = true;
      console.error(`FAIL: supervisor exited with ${child.exitCode ?? `signal ${child.signalCode}`} after shutdown signal.`);
    }
  }
}

try {
  await expectOffline(`http://127.0.0.1:${renderPort}/`);
  await expectOffline(`http://127.0.0.1:${backendPort}/health/live`);
} catch (error) {
  failed = true;
  console.error(`FAIL: ${error.message}`);
}

if (failed) {
  if (logs) console.error("Sanitized service output:\n" + logs);
  process.exitCode = 1;
}
