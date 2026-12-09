"""Planilhas Excel no mesmo estilo do GT Scout.

Arquivos (nomes iguais ao padrao do GT Scout):
  ggleague_partidas_pag1de10_2026-12-07.xlsx    -> aba "Partidas" (tema escuro), 5000 partidas por arquivo
  ggleague_confrontos_pag1de11_2026-12-07.xlsx  -> "Resumo Players", "Resumo Confrontos" e uma aba por player da casa
  ggleague_graficos_2026-12-07.xlsx             -> "Dados dos Graficos" (+ "Stats Oficiais")
"""
import json
import math
import re
from collections import OrderedDict
from datetime import datetime, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select

import data_analyzer as da
from models import Match, PlayerOfficialStats
from statistics_calculator import add_match, derive, empty_row

BRT = ZoneInfo("America/Sao_Paulo")
PAGE_SIZE = 5000
MIN_GAMES_GRAFICOS = 20

_fills = {}


def fill(hex_color):
    if hex_color not in _fills:
        _fills[hex_color] = PatternFill("solid", start_color=hex_color, end_color=hex_color)
    return _fills[hex_color]


_fonts = {}


def font(color=None, bold=False, size=10, name="Calibri"):
    key = (color, bold, size, name)
    if key not in _fonts:
        _fonts[key] = Font(name=name, size=size, bold=bold, color=color)
    return _fonts[key]


CENTER = Alignment(horizontal="center")
LEFT = Alignment(horizontal="left")


def brt_str(dt):
    return dt.replace(tzinfo=timezone.utc).astimezone(BRT).strftime("%Y-%m-%d %H:%M") if dt else ""


def today_brt():
    return datetime.now(BRT).strftime("%Y-%m-%d")


def filename(kind, page=None, pages=None):
    """ggleague_confrontos_pag1de11_2026-12-07.xlsx / ggleague_graficos_2026-12-07.xlsx"""
    if page is None:
        return f"ggleague_{kind}_{today_brt()}.xlsx"
    return f"ggleague_{kind}_pag{page}de{pages}_{today_brt()}.xlsx"


def _to_file(wb):
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _sheet_name(name, used):
    base = re.sub(r"[\[\]:*?/\\]", "", name or "sem nome")[:31] or "sem nome"
    title, n = base, 2
    while title.lower() in used:
        suffix = f" ({n})"
        title = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(title.lower())
    return title


def _widths(ws, widths):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _gray_header(ws, headers):
    ws.append(headers)
    for c in ws[1]:
        c.fill = fill("D9D9D9")
        c.font = font(None, True, 11)
        c.alignment = CENTER


def _dark_header(ws, headers):
    ws.append(headers)
    for c in ws[1]:
        c.fill = fill("0D1117")
        c.font = font("00E5A0", True, 11)
        c.alignment = CENTER


def _center_all(ws, first_row=2):
    for row in ws.iter_rows(min_row=first_row):
        for c in row:
            c.alignment = CENTER


# ------------------------------------------------------------------ paginas
def matches_pages_info(session):
    """[{page, first, last}] - ex.: Pag 1 (1-5000) ... Pag 10 (45001-47534)."""
    total = session.execute(select(func.count()).select_from(Match).where(da.finished_filter())).scalar() or 0
    pages = max(1, math.ceil(total / PAGE_SIZE))
    return [{"page": p, "first": (p - 1) * PAGE_SIZE + 1, "last": min(p * PAGE_SIZE, total)} for p in range(1, pages + 1)], total


def h2h_pages_info(session):
    """Divide os players da casa em arquivos de ate 5000 partidas, sem separar um player entre arquivos."""
    counts = session.execute(
        select(Match.player_a, func.count()).where(da.finished_filter(), Match.player_a.isnot(None))
        .group_by(Match.player_a).order_by(func.lower(Match.player_a))
    ).all()
    pages, cur, n = [], [], 0
    for name, c in counts:
        if cur and n + c > PAGE_SIZE:
            pages.append((cur, n))
            cur, n = [], 0
        cur.append(name)
        n += c
    if cur:
        pages.append((cur, n))
    if not pages:
        pages = [([], 0)]
    return [
        {"page": i, "players": pl, "n_players": len(pl), "n_matches": nm,
         "first": pl[0] if pl else "-", "last": pl[-1] if pl else "-"}
        for i, (pl, nm) in enumerate(pages, 1)
    ]


# ------------------------------------------------------------------ partidas
RES_FILL = {"V": ("1A7A4A", "00FF88"), "D": ("8B1A1A", "FF6B6B"), "E": ("7A6A00", "FFD700")}


def _res(gf, ga):
    return "V" if gf > ga else "D" if gf < ga else "E"


def build_matches_workbook(session, page=1):
    infos, total = matches_pages_info(session)
    pages = len(infos)
    page = min(max(page, 1), pages)
    offset = (page - 1) * PAGE_SIZE
    rows = (
        session.query(Match).filter(da.finished_filter())
        .order_by(Match.start_date.desc(), Match.external_id.desc()).offset(offset).limit(PAGE_SIZE).all()
    )
    wb = Workbook()
    ws = wb.active
    ws.title = "Partidas"
    _dark_header(ws, ["#", "Data", "Player Casa", "Time Casa", "Gols Casa", "Gols Visitante", "Time Visitante",
                      "Player Visitante", "Resultado", "Sala"])
    _widths(ws, [7, 18, 16, 20, 10, 14, 20, 16, 24, 10])
    grey, text = "8B949E", "C9D1D9"
    for i, m in enumerate(rows):
        ws.append([offset + i + 1, brt_str(m.start_date), m.player_a, m.team_a, m.score_a, m.score_b, m.team_b,
                   m.player_b, None, m.stream_name])
        r = ws.max_row
        zebra = fill("161B22" if r % 2 == 0 else "0D1117")
        rh, ra = _res(m.score_a, m.score_b), _res(m.score_b, m.score_a)
        ws.cell(r, 9).value = "Empate" if rh == "E" else f"{m.player_a if rh == 'V' else m.player_b} venceu"
        for c in range(1, 11):
            cell = ws.cell(r, c)
            cell.fill = zebra
            cell.font = font(grey if c in (1, 2, 10) else text)
            cell.alignment = LEFT if c in (2, 4, 7) else CENTER
        for col, res in ((3, rh), (8, ra)):  # player casa / visitante: fundo pela situacao dele
            bg, fg = RES_FILL[res]
            c = ws.cell(r, col)
            c.fill, c.font = fill(bg), font(fg, True)
        for col, res in ((5, rh), (6, ra)):  # gols: cor pela situacao
            ws.cell(r, col).font = font(RES_FILL[res][1], True)
        bg, fg = RES_FILL["E" if rh == "E" else "V"]
        c = ws.cell(r, 9)
        c.fill, c.font = fill(bg), font(fg, True)
    return _to_file(wb), page, pages


# ----------------------------------------------------------------- confrontos
SUMMARY_PLAYERS = ["Player Casa", "Jogos", "Vitórias", "Derrotas", "Empates", "Vitórias (%)", "Derrotas (%)",
                   "Empates (%)", "Média gols partida", "Média gols player casa", "Média gols adversário"]
SUMMARY_PAIRS = ["Player Casa", "Adversário"] + SUMMARY_PLAYERS[1:]
PLAYER_TAB = ["#", "Data", "Player Casa", "Time Casa", "Gols Casa", "Gols Visit.", "Player Visitante",
              "Time Visitante", "Resultado"]
ROW_COLOR = {"V": ("Vitória", "92D050"), "D": ("Derrota", "FF0000"), "E": ("Empate", "FFFF00")}


def _summary_values(s):
    return [s["jogos"], s["v"], s["d"], s["e"], s["v_pct"], s["d_pct"], s["e_pct"], s["media_total"],
            s["media_gp"], s["media_gc"]]


def _format_summary(ws, pct_cols, avg_cols):
    _center_all(ws)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            if c.column in pct_cols:
                c.number_format = "0.0%"
            elif c.column in avg_cols:
                c.number_format = "0.00"
    ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{max(ws.max_row, 1)}"


def build_h2h_workbook(session, page=1):
    infos = h2h_pages_info(session)
    pages = len(infos)
    page = min(max(page, 1), pages)
    players = infos[page - 1]["players"]

    matches = []
    for i in range(0, len(players), 500):
        matches += session.query(Match).filter(da.finished_filter(), Match.player_a.in_(players[i:i + 500])).all()
    matches.sort(key=lambda m: (m.start_date, m.external_id), reverse=True)
    by_player = OrderedDict((p, []) for p in players)
    for m in matches:
        by_player[m.player_a].append(m)

    wb = Workbook()
    ws = wb.active
    ws.title = "Resumo Players"
    _gray_header(ws, SUMMARY_PLAYERS)
    for p, ms in by_player.items():
        s = empty_row()
        for m in ms:
            add_match(s, m.score_a, m.score_b)
        ws.append([p] + _summary_values(derive(s)))
    _format_summary(ws, {6, 7, 8}, {9, 10, 11})
    ws.freeze_panes = "B2"
    _widths(ws, [18, 14, 12, 12, 12, 13, 13, 13, 19, 23, 23])

    ws = wb.create_sheet("Resumo Confrontos")
    _gray_header(ws, SUMMARY_PAIRS)
    for p, ms in by_player.items():
        pairs = {}
        for m in ms:
            add_match(pairs.setdefault(m.player_b or "?", empty_row()), m.score_a, m.score_b)
        for opp in sorted(pairs, key=str.lower):
            ws.append([p, opp] + _summary_values(derive(pairs[opp])))
    _format_summary(ws, {7, 8, 9}, {10, 11, 12})
    ws.freeze_panes = "C2"
    _widths(ws, [18, 18, 8, 10, 10, 10, 13, 13, 13, 19, 23, 23])

    used = {"resumo players", "resumo confrontos"}
    for p, ms in by_player.items():
        ws = wb.create_sheet(_sheet_name(p, used))
        _gray_header(ws, PLAYER_TAB)
        for i, m in enumerate(ms, 1):
            label, color = ROW_COLOR[_res(m.score_a, m.score_b)]
            ws.append([i, brt_str(m.start_date), m.player_a, m.team_a, m.score_a, m.score_b, m.player_b,
                       m.team_b, label])
            for c in ws[ws.max_row]:
                c.fill = fill(color)
                c.alignment = CENTER
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:I{max(ws.max_row, 1)}"
        _widths(ws, [6, 17, 16, 20, 10, 11, 16, 20, 12])
    return _to_file(wb), page, pages


# ------------------------------------------------------------------ graficos
def build_graficos_workbook(session):
    wb = Workbook()
    ws = wb.active
    ws.title = "Dados dos Gráficos"
    _dark_header(ws, ["Player", "PJ", "Méd. GF/P", "Méd. GC/P", "Méd. Total/P", "GF Total", "GC Total", "Saldo"])
    rows = da.players_ranking(session, min_games=MIN_GAMES_GRAFICOS)
    rows.sort(key=lambda r: (-r["media_gp"], -r["jogos"]))
    for i, r in enumerate(rows):
        ws.append([r["player"], r["jogos"], r["media_gp"], r["media_gc"], r["media_total"], r["gf"], r["ga"], r["saldo"]])
        n = ws.max_row
        for c in ws[n]:
            c.fill = fill("161B22" if n % 2 == 0 else "0D1117")
            c.font = font("E6EDF3" if c.column == 1 else "C9D1D9", c.column == 1, 11)
            c.alignment = CENTER
    ws.freeze_panes = "A2"
    _widths(ws, [20, 6, 14, 14, 16, 10, 10, 10])

    fields = [
        ("participantName", "Player"), ("matchesPlayed", "Jogos"), ("matchesWinPct", "Vitórias %"),
        ("matchesWon", "V"), ("matchesDrawn", "E"), ("matchesLost", "D"), ("goalsFor", "Gols Pró"),
        ("goalsAgainst", "Gols Contra"), ("avgExpectedGoals", "xG médio"), ("avgPossession", "Posse %"),
        ("avgShots", "Chutes/jogo"), ("totalShotAccuracyPct", "Precisão chutes %"),
        ("totalPassAccuracyPct", "Precisão passes %"), ("avgTacklesWon", "Desarmes ganhos/jogo"),
        ("matchesCleansheet", "Jogos sem sofrer gol"),
    ]
    official = session.query(PlayerOfficialStats).order_by(PlayerOfficialStats.matches_played.desc()).all()
    if official:
        ws2 = wb.create_sheet("Stats Oficiais")
        _gray_header(ws2, [f[1] for f in fields])
        for o in official:
            data = json.loads(o.payload)
            ws2.append([data.get(f[0]) for f in fields])
        _center_all(ws2)
        ws2.freeze_panes = "B2"
        _widths(ws2, [18] + [14] * (len(fields) - 1))
    return _to_file(wb)


def h2h_page_count(session):
    return len(h2h_pages_info(session))
