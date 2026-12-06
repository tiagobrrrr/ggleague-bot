"""
probe_ggleague.py - testa os endpoints do GG League (h2hggl.com).

Uso:
  python probe_ggleague.py                   # testa os 4 endpoints e salva amostras (amostra_*.json)
  python probe_ggleague.py watch [min] [seg] # acompanha /live por [min] minutos (padrao 15),
                                             # consultando a cada [seg] segundos (padrao 30)
  python probe_ggleague.py "https://..."     # testa outras URLs (ex.: historico/resultados)

Cole a saida do terminal na conversa para eu analisar.
"""
import json
import sys
import time

import requests

API = "https://api-h2h.cdn-hudstats.com/v1"

# Sem if-none-match de proposito: com ele o servidor pode devolver 304 e corpo vazio.
HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "origin": "https://h2hggl.com",
    "referer": "https://h2hggl.com/",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
    ),
}
SHOW = ("server", "cf-ray", "cf-cache-status", "x-cache", "etag", "cache-control", "content-type")


def items_of(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list):
                return v
    return []


def probe(url, params=None, save=None):
    print("=" * 70)
    print("GET", url, params or "")
    try:
        r = requests.get(url, headers=HEADERS, params=params, timeout=20)
    except Exception as e:
        print("  ERRO DE REDE:", type(e).__name__, e)
        return
    print("  status:", r.status_code, "| bytes:", len(r.content))
    for h in SHOW:
        if h in r.headers:
            print(f"  {h}: {r.headers[h]}")
    if r.status_code != 200:
        print("  corpo (inicio):", r.text[:200].replace("\n", " "))
        return
    try:
        data = r.json()
    except ValueError:
        print("  resposta nao e JSON:", r.text[:200])
        return
    if isinstance(data, list):
        print("  lista com", len(data), "itens")
    elif isinstance(data, dict):
        print("  objeto com chaves:", ", ".join(data.keys()))
    items = items_of(data)
    if items and isinstance(items[0], dict):
        print("  campos do 1o item:", ", ".join(items[0].keys()))
        status = sorted({str(i.get("status")) for i in items if isinstance(i, dict) and "status" in i})
        if status:
            print("  valores de status:", ", ".join(status))
        datas = sorted(str(i["startDate"]) for i in items if isinstance(i, dict) and i.get("startDate"))
        if datas:
            print("  janela de startDate:", datas[0], "->", datas[-1])
    if save:
        with open(save, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print("  salvo em", save)


def watch(minutes=15, every=30):
    """Acompanha /live: mostra quando uma partida aparece, muda de placar ou some da lista."""
    print(f"Acompanhando {API}/live/fifa por {minutes} min, a cada {every}s (Ctrl+C para parar)")
    end = time.time() + minutes * 60
    seen = {}
    while time.time() < end:
        stamp = time.strftime("%H:%M:%S")
        try:
            r = requests.get(f"{API}/live/fifa", headers=HEADERS, timeout=20)
            r.raise_for_status()
            items = items_of(r.json())
        except Exception as e:
            print(stamp, "ERRO", type(e).__name__, e)
            time.sleep(every)
            continue
        now = {str(m.get("externalId")): m for m in items if isinstance(m, dict)}
        for k, m in now.items():
            nome = f'{m.get("participantAName")} x {m.get("participantBName")}'
            placar = f'{m.get("teamAScore")}-{m.get("teamBScore")}'
            st = m.get("status")
            if k not in seen:
                print(f"{stamp} NOVA   {k} {nome} placar={placar} status={st}")
            elif seen[k] != (placar, st):
                print(f"{stamp} MUDOU  {k} {nome} placar={placar} status={st}")
            seen[k] = (placar, st)
        for k in [k for k in seen if k not in now]:
            print(f"{stamp} SUMIU  {k} ultimo placar visto={seen[k][0]} status={seen[k][1]}")
            del seen[k]
        time.sleep(every)


def main():
    args = sys.argv[1:]
    if args and args[0] == "watch":
        minutes = int(args[1]) if len(args) > 1 else 15
        every = int(args[2]) if len(args) > 2 else 30
        watch(minutes, every)
    elif args:
        for i, url in enumerate(args, 1):
            probe(url, save=f"amostra_{i}.json")
    else:
        for lim in (15, 100, 500):
            probe(f"{API}/participant/fifa", {"limit": lim}, save=f"amostra_participantes_{lim}.json")
        probe(f"{API}/schedule/upcoming/fifa", save="amostra_agendadas.json")
        probe(f"{API}/schedule/past/fifa", save="amostra_finalizadas.json")
        probe(f"{API}/live/fifa", save="amostra_ao_vivo.json")


if __name__ == "__main__":
    main()
