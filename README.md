# ggleague

Bot que coleta os resultados do **GG League** (e-soccer, `h2hggl.com`), guarda no CockroachDB e mostra
um dashboard com planilhas Excel. Mesma ideia do `gtleagues-bot`.

## Como funciona

```
PC com Windows (a cada 5 min)  ->  gg_coletor.py  ->  POST /webhook/ingest  ->  Render (Flask)  ->  CockroachDB
        busca na API do GG League                      (header X-Webhook-Key)       dashboard + Excel
```

O coletor roda no **PC** (Agendador de Tarefas): a Cloudflare da API devolve 403 para IPs de datacenter (GitHub Actions, Render).
Fontes (`api-h2h.cdn-hudstats.com/v1`):

| Endpoint | Uso |
|---|---|
| `schedule/past/fifa` | resultados finalizados (fonte principal) |
| `live/fifa` | partidas ao vivo |
| `schedule/upcoming/fifa` | partidas agendadas |
| `participant/fifa` | estatisticas oficiais dos jogadores (enviadas de hora em hora) |

**Atencao:** o `past` devolve so as ultimas ~15 partidas (cerca de 1 hora). Por isso o cron roda a cada 10 minutos
e o coletor avisa (`warning`) se uma execucao nao encontrar nenhuma partida ja conhecida (lacuna).
Se a API aceitar `?limit=`, defina a variavel `GG_PAST_LIMIT` no GitHub para ampliar a janela.

## Deploy

1. **Repositorio:** suba estes arquivos para um repositorio novo (`ggleague`) no GitHub.
2. **Render:** New > Web Service > esse repositorio (o `render.yaml` ja configura). Variaveis:
   - `DATABASE_URL` = string de conexao do CockroachDB (`postgresql://...:26257/...`)
   - `WEBHOOK_KEY` = uma chave longa e aleatoria
3. **GitHub:** Settings > Secrets and variables > Actions:
   - Secrets: `SERVER_URL` (ex.: `https://ggleague.onrender.com`) e `WEBHOOK_KEY` (a mesma do Render)
   - Variable (opcional): `GG_PAST_LIMIT`
4. **Actions > GG Coletor > Run workflow** (marque `force_stats` na primeira vez).

Os cron agendados do GitHub podem atrasar e sao desativados apos 60 dias sem atividade no repositorio.

## Paginas

`/` painel · `/matches` partidas (filtros por player e sala) · `/scheduled` ao vivo e agendadas · `/players` ranking
· `/statistics?player=NOME` · `/head-to-head?a=&b=` · `/downloads` planilhas

## Planilhas (`/downloads`)

- **Confrontos** (`/download/excel/h2h?page=N`): abas *Resumo Players*, *Resumo Confrontos* e uma aba por player da casa.
  Linha verde = vitoria da casa, vermelha = derrota, amarela = empate. Maximo de 5000 partidas por arquivo,
  sem dividir um player entre arquivos. Horarios em BRT.
- **Partidas** (`/download/excel/matches?page=N`) e **Estatisticas** (`/download/excel/stats`).

## Regras dos dados

- Chave unica = `externalId`; reenviar a mesma partida nunca duplica.
- O status so avanca (`scheduled` < `live` < `finished`); um envio atrasado nao desfaz um resultado.
- Partidas canceladas (`isCancelled`) ficam no banco, mas fora das estatisticas e das planilhas.
- `GG_TOURNAMENT` (padrao `GG League`) filtra partidas de outros torneios, quando o JSON traz `tournamentName`.

## Rodar local

```bash
pip install -r requirements.txt
cp .env.example .env   # sem DATABASE_URL usa SQLite local (ggleague.db)
WEBHOOK_KEY=teste python app.py
SERVER_URL=http://localhost:5000 WEBHOOK_KEY=teste python gg_coletor.py
```

`probe_ggleague.py` testa os endpoints do GG League (`python probe_ggleague.py`, ou `watch` para acompanhar o `/live`).

## Envio manual (/upload)

Em vez de coletar sozinho, o bot aceita arquivos JSON das APIs na pagina `/upload` (protegida pela `WEBHOOK_KEY`).
Ele identifica finalizadas, ao vivo, agendadas e estatisticas, grava o que e novo, descarta as repetidas
(chave = `externalId`; o status so avanca) e avisa se houver **lacuna** entre o ultimo jogo do banco e o envio.

`python baixar_apis.py` baixa as 4 APIs para a pasta `coletas/`, prontas para o upload.
**A API de finalizadas guarda so ~1 hora (15 partidas): envie pelo menos a cada 50 minutos.**
