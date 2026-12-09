"""Calculos puros (sem banco): resultado, aproveitamento e medias."""


def result_for_home(score_a, score_b):
    """V/E/D do ponto de vista de quem joga em casa (lado A)."""
    if score_a > score_b:
        return "V"
    if score_a < score_b:
        return "D"
    return "E"


def derive(row):
    """Acrescenta saldo, aproveitamento e medias a um dict com jogos, v, e, d, gf, ga."""
    j = row.get("jogos") or 0
    gf, ga = row.get("gf") or 0, row.get("ga") or 0
    v, e = row.get("v") or 0, row.get("e") or 0
    row["saldo"] = gf - ga
    row["aproveitamento"] = round(100 * (3 * v + e) / (3 * j), 1) if j else 0.0
    row["media_gp"] = round(gf / j, 2) if j else 0.0
    row["media_gc"] = round(ga / j, 2) if j else 0.0
    row["media_total"] = round((gf + ga) / j, 2) if j else 0.0
    row["v_pct"] = v / j if j else 0.0
    row["d_pct"] = (row.get("d") or 0) / j if j else 0.0
    row["e_pct"] = e / j if j else 0.0
    return row


def empty_row():
    return {"jogos": 0, "v": 0, "e": 0, "d": 0, "gf": 0, "ga": 0}


def add_match(row, gf, ga):
    """Soma uma partida (gf = gols do jogador, ga = gols sofridos) ao resumo."""
    row["jogos"] += 1
    row["gf"] += gf
    row["ga"] += ga
    if gf > ga:
        row["v"] += 1
    elif gf < ga:
        row["d"] += 1
    else:
        row["e"] += 1
    return row
