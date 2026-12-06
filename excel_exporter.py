"""Planilhas Excel no mesmo estilo do gtleagues-bot.

Confrontos: abas "Resumo Players" e "Resumo Confrontos" + uma aba por player da casa.
Cada linha e pintada de verde (vitoria da casa), vermelho (derrota) ou amarelo (empate).
Os downloads sao paginados: no maximo 5000 partidas por arquivo, sem dividir um player em dois arquivos.
"""
import math
import re
from collections import OrderedDict
from datetime import timezone
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import func, select

import data_analyzer as da
from models import Match, PlayerOfficialStats
from statistics_calculator import add_match, derive, empty_row, result_for_home

BRT = ZoneInfo("America/Sao_Paulo")
PAGE_SIZE = 5000
GREEN = PatternFill("solid", start_color="C6EFCE", end_color="C6EFCE")
RED = PatternFill("solid", start_color="FFC7CE", end_color="FFC7CE")
YELLOW = PatternFill("solid", start_color="FFEB9C", end_color="FFEB9C")
HEADER_FILL = PatternFill("solid", start_color="1F3864", end_color="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")
RESULT_FILL = {"V": GREEN, "D": RED, "E": YELLOW}


def brt_str(dt):
    return dt.replace(tzinfo=timezone.utc).astimezone(BRT).strftime("%d/%m/%Y %H:%M") if dt else ""


def _cell(ws, value, fill=None, font=None, center=False):
    c = WriteOnlyCell(ws, value=value)
    if fill is not None:
        c.fill = fill
    if font is not None:
        c.font = font
    if center:
        c.alignment = Alignment(horizontal="center")
    return c


def _new_sheet(wb, title, headers, widths):
    ws = wb.create_sheet(title)
    ws.freeze_panes = "A2"
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    ws.append([_cell(ws, h, HEADER_FILL, HEADER_FONT, True) for h in headers])
    return ws


def _row(ws, values, fill=None):
    ws.append([_cell(ws, v, fill) for v in values])


def _sheet_name(name, used):
    base = re.sub(r"[\[\]:*?/\\]", "", name or "sem nome")[:31] or "sem nome"
    title, n = base, 2
    while title.lower() in used:
        suffix = f" ({n})"
        title = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(title.lower())
    return title


def _to_file(wb):
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _page_info(total, page):
    pages = max(1, math.ceil(total / PAGE_SIZE))
    return pages, min(max(page, 1), pages)


# ---------------------------------------------------------------- partidas
def build_matches_workbook(session, page=1):
    total = session.execute(select(func.count()).select_from(Match).where(da.finished_filter())).scalar() or 0
    pages, page = _page_info(total, page)
    rows = (
        session.query(Match).filter(da.finished_filter())
        .order_by(Match.start_date.desc()).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE).all()
    )
    wb = Workbook(write_only=True)
    ws = _new_sheet(
        wb, "Partidas",
        ["Data (BRT)", "Sala", "Time Casa", "Player Casa", "Gols Casa", "Gols Fora", "Player Fora", "Time Fora",
         "Total Gols", "Resultado", "ID"],
        [18, 11, 22, 16, 10, 10, 16, 22, 11, 11, 16],
    )
    for m in rows:
        res = result_for_home(m.score_a, m.score_b)
        _row(ws, [brt_str(m.start_date), m.stream_name, m.team_a, m.player_a, m.score_a, m.score_b,
                  m.player_b, m.team_b, m.score_a + m.score_b, res, m.external_id], RESULT_FILL[res])
    return _to_file(wb), page, pages


# --------------------------------------------------------------- confrontos
def _pages_of_players(session):
    counts = session.execute(
        select(Match.player_a, func.count()).where(da.finished_filter(), Match.player_a.isnot(None))
        .group_by(Match.player_a).order_by(Match.player_a)
    ).all()
    pages, cur, n = [], [], 0
    for name, c in counts:
        if cur and n + c > PAGE_SIZE:
            pages.append(cur)
            cur, n = [], 0
        cur.append(name)
        n += c
    if cur:
        pages.append(cur)
    return pages or [[]]


def h2h_page_count(session):
    return len(_pages_of_players(session))


def build_h2h_workbook(session, page=1):
    all_pages = _pages_of_players(session)
    pages = len(all_pages)
    page = min(max(page, 1), pages)
    players = all_pages[page - 1]

    matches = []
    for i in range(0, len(players), 500):
        matches += (
            session.query(Match).filter(da.finished_filter(), Match.player_a.in_(players[i:i + 500])).all()
        )
    matches.sort(key=lambda m: (m.player_a.lower(), m.start_date))

    by_player = OrderedDict((p, []) for p in players)
    for m in matches:
        by_player[m.player_a].append(m)

    wb = Workbook(write_only=True)

    # Resumo Players (so jogos em que o player foi a casa)
    ws = _new_sheet(
        wb, "Resumo Players",
        ["Player (casa)", "Jogos", "V", "E", "D", "Gols Pro", "Gols Contra", "Saldo", "Media Gols/Jogo",
         "Aproveitamento %"],
        [18, 8, 7, 7, 7, 10, 12, 8, 16, 16],
    )
    for p, ms in by_player.items():
        s = empty_row()
        for m in ms:
            add_match(s, m.score_a, m.score_b)
        derive(s)
        _row(ws, [p, s["jogos"], s["v"], s["e"], s["d"], s["gf"], s["ga"], s["saldo"], s["media_total"],
                  s["aproveitamento"]])

    # Resumo Confrontos (casa x fora)
    ws = _new_sheet(
        wb, "Resumo Confrontos",
        ["Player (casa)", "Player (fora)", "Jogos", "V", "E", "D", "Gols Pro", "Gols Contra", "Media Gols/Jogo"],
        [18, 18, 8, 7, 7, 7, 10, 12, 16],
    )
    for p, ms in by_player.items():
        pairs = OrderedDict()
        for m in ms:
            add_match(pairs.setdefault(m.player_b or "?", empty_row()), m.score_a, m.score_b)
        for opp in sorted(pairs, key=str.lower):
            s = derive(pairs[opp])
            _row(ws, [p, opp, s["jogos"], s["v"], s["e"], s["d"], s["gf"], s["ga"], s["media_total"]])

    # Uma aba por player da casa
    used = {"resumo players", "resumo confrontos"}
    headers = ["Data (BRT)", "Sala", "Time Casa", "Player Casa", "Gols Casa", "Gols Fora", "Player Fora",
               "Time Fora", "Total Gols", "Resultado"]
    widths = [18, 11, 22, 16, 10, 10, 16, 22, 11, 11]
    for p, ms in by_player.items():
        ws = _new_sheet(wb, _sheet_name(p, used), headers, widths)
        for m in ms:
            res = result_for_home(m.score_a, m.score_b)
            _row(ws, [brt_str(m.start_date), m.stream_name, m.team_a, m.player_a, m.score_a, m.score_b,
                      m.player_b, m.team_b, m.score_a + m.score_b, res], RESULT_FILL[res])
    return _to_file(wb), page, pages


# ------------------------------------------------------------- estatisticas
def build_stats_workbook(session):
    wb = Workbook(write_only=True)
    ws = _new_sheet(
        wb, "Estatisticas",
        ["Player", "Jogos", "V", "E", "D", "Gols Pro", "Gols Contra", "Saldo", "Media GP", "Media GC",
         "Media Total", "Aproveitamento %"],
        [18, 8, 7, 7, 7, 10, 12, 8, 10, 10, 12, 16],
    )
    for r in da.players_ranking(session, order="jogos"):
        _row(ws, [r["player"], r["jogos"], r["v"], r["e"], r["d"], r["gf"], r["ga"], r["saldo"],
                  r["media_gp"], r["media_gc"], r["media_total"], r["aproveitamento"]])

    import json
    fields = [
        ("participantName", "Player"), ("matchesPlayed", "Jogos"), ("matchesWinPct", "Vitorias %"),
        ("matchesWon", "V"), ("matchesDrawn", "E"), ("matchesLost", "D"), ("goalsFor", "Gols Pro"),
        ("goalsAgainst", "Gols Contra"), ("avgExpectedGoals", "xG medio"), ("avgPossession", "Posse %"),
        ("avgShots", "Chutes/jogo"), ("totalShotAccuracyPct", "Precisao chutes %"),
        ("totalPassAccuracyPct", "Precisao passes %"), ("avgTacklesWon", "Desarmes ganhos/jogo"),
        ("matchesCleansheet", "Jogos sem sofrer gol"),
    ]
    ws = _new_sheet(wb, "Stats Oficiais", [f[1] for f in fields], [18] + [14] * (len(fields) - 1))
    for o in session.query(PlayerOfficialStats).order_by(PlayerOfficialStats.matches_played.desc()).all():
        data = json.loads(o.payload)
        _row(ws, [data.get(f[0]) for f in fields])
    return _to_file(wb)
