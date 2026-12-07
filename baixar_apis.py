"""
baixar_apis.py - baixa as 4 APIs do GG League e salva em arquivos JSON para voce enviar em /upload.

Uso:   python baixar_apis.py
Saida: pasta "coletas" com arquivos como 2026-12-07_0000_finalizadas.json

ATENCAO: a API de finalizadas devolve so as ultimas ~15 partidas (cerca de 1 hora).
Para nao perder jogos, rode e envie pelo menos a cada 50 minutos.
"""
import os
import sys
import time
from datetime import datetime

import requests

API = "https://api-h2h.cdn-hudstats.com/v1"
ENDPOINTS = {
    "finalizadas": "schedule/past/fifa",
    "ao_vivo": "live/fifa",
    "agendadas": "schedule/upcoming/fifa",
    "estatisticas": "participant/fifa?limit=15",
}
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


def main():
    pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "coletas")
    os.makedirs(pasta, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    ok = 0
    for nome, caminho in ENDPOINTS.items():
        try:
            r = requests.get(f"{API}/{caminho}", headers=HEADERS, timeout=25)
        except requests.RequestException as e:
            print(f"[erro] {nome}: {type(e).__name__}")
            continue
        if r.status_code != 200:
            print(f"[erro] {nome}: HTTP {r.status_code}")
            continue
        destino = os.path.join(pasta, f"{stamp}_{nome}.json")
        with open(destino, "wb") as f:
            f.write(r.content)
        try:
            n = len(r.json())
        except ValueError:
            n = "?"
        print(f"[ok] {nome}: {n} itens -> {destino}")
        ok += 1
        time.sleep(1)
    print(f"\n{ok} de {len(ENDPOINTS)} arquivos salvos em {pasta}")
    print("Agora envie esses arquivos na pagina /upload do bot.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
