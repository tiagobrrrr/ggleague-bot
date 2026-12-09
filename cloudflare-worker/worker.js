// ggleague - coletor em Cloudflare Worker (roda 24h, sem PC).
// Mesma logica do gg_coletor.py: busca no GG League e envia ao servidor do Render.
//
// Variaveis (Settings > Variables and Secrets):
// SERVER_URL   texto   ex.: https://ggleague-bot.onrender.com
// WEBHOOK_KEY  secret  a mesma chave do Render
// GG_API_BASE  texto   opcional (padrao https://api-h2h.cdn-hudstats.com/v1)
// Cron Trigger: a cada 5 minutos (veja as instrucoes de uso)
//
// Teste manual no navegador:  https://SEU-WORKER.workers.dev/?key=SUA_CHAVE&stats=1
const DEFAULT_API = "https://api-h2h.cdn-hudstats.com/v1";
const GAME = "fifa";
const BATCH = 50;
const HEADERS = {
  accept: "application/json, text/plain, */*",
  "accept-language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
  origin: "https://h2hggl.com",
  referer: "https://h2hggl.com/",
  "user-agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36",
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const itemsOf = (d) => (Array.isArray(d) ? d : Object.values(d || {}).find(Array.isArray) || []);

async function apiGet(base, path, log) {
  for (let i = 1; i <= 3; i++) {
    try {
      const r = await fetch(`${base}/${path}`, { headers: HEADERS });
      if (r.ok) return itemsOf(await r.json());
      log(`${path}: HTTP ${r.status}${r.status === 403 || r.status === 429 ? " (possivel bloqueio)" : ""}`);
      if (r.status >= 400 && r.status < 500 && r.status !== 403 && r.status !== 429) break;
    } catch (e) {
      log(`${path}: ${e}`);
    }
    await sleep(1500 * i);
  }
  return null;
}

async function post(server, key, source, items, log) {
  let done = 0;
  for (let i = 0; i < items.length; i += BATCH) {
    const batch = items.slice(i, i + BATCH);
    let ok = false;
    for (let t = 1; t <= 4 && !ok; t++) {
      try {
        const r = await fetch(`${server}/webhook/ingest`, {
          method: "POST",
          headers: { "X-Webhook-Key": key, "Content-Type": "application/json" },
          body: JSON.stringify({ [source]: batch }),
        });
        if (r.ok) {
          const x = (await r.json())[source] || {};
          done += (x.new || 0) + (x.updated || 0) + (x.players || 0);
          ok = true;
        } else {
          log(`${source}: HTTP ${r.status} no lote ${i / BATCH + 1}`);
        }
      } catch (e) {
        log(`${source}: ${e}`);
      }
      if (!ok) await sleep(3000 * t);
    }
    if (!ok) throw new Error(`${source}: lote falhou`);
  }
  return done;
}

async function collect(env, log, forceStats = false) {
  const server = (env.SERVER_URL || "").replace(/\/+$/, "");
  const key = env.WEBHOOK_KEY || "";
  const base = (env.GG_API_BASE || DEFAULT_API).replace(/\/+$/, "");
  if (!server || !key) throw new Error("Defina SERVER_URL e WEBHOOK_KEY.");

  // acorda o servidor (Render free dorme)
  let awake = false;
  for (let i = 1; i <= 7 && !awake; i++) {
    try {
      awake = (await fetch(`${server}/api/ping`)).ok;
    } catch (e) {
      /* tenta de novo */
    }
    if (!awake) {
      log(`aguardando o servidor acordar (${i}/7)`);
      await sleep(10000);
    }
  }
  if (!awake) throw new Error("Servidor nao respondeu.");

  const kr = await fetch(`${server}/api/known-ids?hours=72`, { headers: { "X-Webhook-Key": key } });
  if (kr.status === 401) throw new Error("WEBHOOK_KEY recusada pelo servidor (401).");
  if (!kr.ok) throw new Error(`known-ids: HTTP ${kr.status}`);
  const known = new Set((await kr.json()).ids || []);

  const past = await apiGet(base, `schedule/past/${GAME}`, log);
  const live = await apiGet(base, `live/${GAME}`, log);
  const upcoming = await apiGet(base, `schedule/upcoming/${GAME}`, log);
  if (past === null && live === null && upcoming === null) {
    throw new Error("Nenhum endpoint respondeu. Provavel bloqueio (403) ou mudanca na API.");
  }

  let sent = 0;
  if (past !== null) {
    const fresh = past.filter((m) => m && !known.has(m.externalId));
    log(`past: ${past.length} itens, ${fresh.length} novos`);
    if (known.size && past.length && fresh.length === past.length) {
      log("AVISO: nenhuma partida do historico ja era conhecida (possivel lacuna entre execucoes).");
    }
    sent += await post(server, key, "past", fresh, log);
  }
  if (live !== null) sent += await post(server, key, "live", live, log);
  if (upcoming !== null) sent += await post(server, key, "upcoming", upcoming, log);

  if (forceStats || new Date().getUTCMinutes() < 15) {
    const stats = await apiGet(base, `participant/${GAME}?limit=15`, log);
    if (stats && stats.length) {
      await post(server, key, "participants", stats, log);
      log(`estatisticas oficiais: ${stats.length} jogadores`);
    }
  }
  log(`concluido: ${sent} registros novos/atualizados`);
  if (past === null) throw new Error("O endpoint de partidas finalizadas (past) falhou nesta execucao.");
}

export default {
  // execucao agendada (Cron Trigger)
  async scheduled(event, env) {
    await collect(env, (m) => console.log(m));
  },
  // teste manual: /?key=SUA_CHAVE&stats=1  (sem a chave certa nao faz nada)
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!env.WEBHOOK_KEY || url.searchParams.get("key") !== env.WEBHOOK_KEY) return new Response("ok");
    const lines = [];
    try {
      await collect(env, (m) => lines.push(m), url.searchParams.has("stats"));
    } catch (e) {
      lines.push("ERRO: " + e.message);
    }
    return new Response(lines.join("\n"), { headers: { "content-type": "text/plain; charset=utf-8" } });
  },
};
