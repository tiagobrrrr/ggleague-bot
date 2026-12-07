"""
Coletor do ggleague - roda no PC (Agendador de Tarefas do Windows) e envia os dados ao servidor.
Obs.: a API bloqueia (403) IPs de datacenter como o do GitHub Actions; de casa funciona.

Fluxo:
  1. acorda o servidor (Render free dorme) e pergunta quais partidas finalizadas ele ja tem;
  2. busca no GG League: finalizadas (past), ao vivo (live), agendadas (upcoming) e, de hora em hora,
     as estatisticas oficiais dos jogadores (participant);
  3. envia ao /webhook/ingest em lotes de 50 (so as finalizadas que o servidor ainda nao tem).

Variaveis de ambiente:
  SERVER_URL      (obrigatoria) ex.: https://ggleague.onrender.com
  WEBHOOK_KEY     (obrigatoria) mesma chave configurada no servidor
  GG_API_BASE     padrao https://api-h2h.cdn-hudstats.com/v1
  GG_GAME         padrao fifa
  GG_PAST_LIMIT   opcional: tenta pedir mais partidas finalizadas (?limit=N)
  GG_STATS_LIMIT  padrao e maximo 15 (a API recusa valores maiores)
  GG_FORCE_STATS  1 para enviar as estatisticas oficiais em toda execucao
"""
import os
import sys
import time
from datetime import datetime, timezone

import requests

SERVER_URL = (os.environ.get("SERVER_URL") or "").rstrip("/")
WEBHOOK_KEY = os.environ.get("WEBHOOK_KEY") or ""
API_BASE = (os.environ.get("GG_API_BASE") or "https://api-h2h.cdn-hudstats.com/v1").rstrip("/")
GAME = os.environ.get("GG_GAME") or "fifa"
PAST_LIMIT = os.environ.get("GG_PAST_LIMIT") or ""
STATS_LIMIT = min(int(os.environ.get("GG_STATS_LIMIT") or 15), 15)  # a API recusa limit > 15
FORCE_STATS = (os.environ.get("GG_FORCE_STATS") or "").lower() in ("1", "true", "yes")
BATCH = 50

HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "origin": "https://h2hggl.com",
    "referer": "https://h2hggl.com/",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
    ),
}


def log(level, msg):
    """level: notice | warning | error (viram anotacoes no painel do GitHub Actions)."""
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::{level}::{msg}", flush=True)
    else:
        print(f"{datetime.now().strftime('%d/%m %H:%M:%S')} [{level}] {msg}", flush=True)


def items_of(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list):
                return v
    return []


def api_get(path, params=None, tries=3):
    """GET na API do GG League. Retorna (lista de itens | None, codigo HTTP)."""
    url = f"{API_BASE}/{path}"
    code = None
    for attempt in range(1, tries + 1):
        try:
            r = requests.get(url, headers=HEADERS, params=params, timeout=25)
            code = r.status_code
            if code == 200:
                return items_of(r.json()), code
            if code in (403, 429):
                log("warning", f"{path}: HTTP {code} (possivel bloqueio)")
            elif 400 <= code < 500:
                log("warning", f"{path}: HTTP {code}: {r.text[:150]}")
                break  # erro do pedido, repetir nao adianta
        except (requests.RequestException, ValueError) as e:
            log("warning", f"{path}: {type(e).__name__}: {e}")
        time.sleep(2 * attempt)
    return None, code


def server_headers():
    return {"X-Webhook-Key": WEBHOOK_KEY, "Content-Type": "application/json"}


def wake_server():
    for attempt in range(1, 8):
        try:
            if requests.get(f"{SERVER_URL}/api/ping", timeout=40).status_code == 200:
                return True
        except requests.RequestException:
            pass
        log("notice", f"aguardando o servidor acordar ({attempt}/7)")
        time.sleep(10)
    return False


def known_ids():
    r = requests.get(f"{SERVER_URL}/api/known-ids", headers=server_headers(), params={"hours": 72}, timeout=40)
    if r.status_code == 401:
        raise SystemExit("WEBHOOK_KEY recusada pelo servidor (401). Confira o secret.")
    r.raise_for_status()
    return set(r.json().get("ids", []))


def post(source, items):
    """Envia uma lista em lotes de 50. Retorna o total de partidas novas ou atualizadas."""
    done, failed_in_row = 0, 0
    for i in range(0, len(items), BATCH):
        batch = items[i:i + BATCH]
        for attempt in range(1, 5):
            try:
                r = requests.post(f"{SERVER_URL}/webhook/ingest", json={source: batch},
                                  headers=server_headers(), timeout=60)
                if r.status_code == 200:
                    res = r.json().get(source, {})
                    done += res.get("new", 0) + res.get("updated", 0) + res.get("players", 0)
                    failed_in_row = 0
                    break
                log("warning", f"{source}: HTTP {r.status_code} no lote {i // BATCH + 1}")
            except requests.RequestException as e:
                log("warning", f"{source}: {type(e).__name__}")
            time.sleep(3 * attempt)
        else:
            failed_in_row += 1
            if failed_in_row >= 2:
                raise SystemExit(f"{source}: dois lotes seguidos falharam, abortando")
    return done


def window(items):
    dates = sorted(str(m.get("startDate")) for m in items if isinstance(m, dict) and m.get("startDate"))
    return f"{dates[0]} -> {dates[-1]}" if dates else "sem datas"


def main():
    if not SERVER_URL or not WEBHOOK_KEY:
        raise SystemExit("Defina SERVER_URL e WEBHOOK_KEY.")
    if not wake_server():
        raise SystemExit("Servidor nao respondeu.")
    known = known_ids()

    past, c1 = api_get(f"schedule/past/{GAME}", {"limit": PAST_LIMIT} if PAST_LIMIT else None)
    live, c2 = api_get(f"live/{GAME}")
    upcoming, c3 = api_get(f"schedule/upcoming/{GAME}")

    if past is None and live is None and upcoming is None:
        raise SystemExit(f"Nenhum endpoint respondeu (HTTP {c1}/{c2}/{c3}). Provavel bloqueio ou mudanca na API.")

    sent = 0
    if past is not None:
        new_past = [m for m in past if isinstance(m, dict) and m.get("externalId") not in known]
        overlap = len(past) - len(new_past)
        log("notice", f"past: {len(past)} itens ({window(past)}), {len(new_past)} novos")
        if known and past and overlap == 0:
            log("warning", "Nenhuma partida do historico ja era conhecida: pode ter ficado uma lacuna "
                           "entre execucoes (aumente a frequencia do cron ou use GG_PAST_LIMIT).")
        if not past:
            log("warning", "past veio vazio.")
        sent += post("past", new_past)
    if live is not None:
        sent += post("live", live)
    if upcoming is not None:
        sent += post("upcoming", upcoming)

    if FORCE_STATS or datetime.now(timezone.utc).minute < 15:
        stats, _ = api_get(f"participant/{GAME}", {"limit": STATS_LIMIT})
        if stats:
            post("participants", stats)
            log("notice", f"estatisticas oficiais: {len(stats)} jogadores")

    log("notice", f"concluido: {sent} registros novos/atualizados")
    if past is None:
        raise SystemExit("O endpoint de partidas finalizadas (past) falhou nesta execucao.")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if e.code not in (None, 0):
            log("error", str(e.code))
        sys.exit(1 if e.code not in (None, 0) else 0)
