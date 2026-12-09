"""Consultas ao banco usadas pelo dashboard e pelas planilhas."""
import json
from datetime import timedelta

from sqlalchemy import and_, case, func, literal, select, union_all

from models import Match, PlayerOfficialStats, utcnow
from statistics_calculator import add_match, derive, empty_row, result_for_home


def finished_filter():
    return and_(
        Match.status == "finished",
        Match.is_cancelled.is_(False),
        Match.score_a.isnot(None),
        Match.score_b.isnot(None),
    )


def _per_player_rows():
    """Uma linha por jogador em cada partida finalizada (lado A e lado B)."""
    fin = finished_filter()
    a = select(Match.player_a.label("player"), Match.score_a.label("gf"), Match.score_b.label("ga")).where(fin)
    b = select(Match.player_b.label("player"), Match.score_b.label("gf"), Match.score_a.label("ga")).where(fin)
    return union_all(a, b).subquery("pm")


def players_ranking(session, search=None, min_games=0, order="jogos"):
    pm = _per_player_rows()
    q = (
        select(
            pm.c.player.label("player"),
            func.count().label("jogos"),
            func.sum(case((pm.c.gf > pm.c.ga, 1), else_=0)).label("v"),
            func.sum(case((pm.c.gf == pm.c.ga, 1), else_=0)).label("e"),
            func.sum(case((pm.c.gf < pm.c.ga, 1), else_=0)).label("d"),
            func.sum(pm.c.gf).label("gf"),
            func.sum(pm.c.ga).label("ga"),
        )
        .where(pm.c.player.isnot(None))
        .group_by(pm.c.player)
    )
    if search:
        q = q.where(func.lower(pm.c.player).like(f"%{search.lower()}%"))
    rows = []
    for r in session.execute(q).all():
        row = {k: (int(v) if k != "player" else v) for k, v in r._mapping.items()}
        if row["jogos"] >= min_games:
            rows.append(derive(row))
    keys = {
        "jogos": lambda r: -r["jogos"],
        "aproveitamento": lambda r: (-r["aproveitamento"], -r["jogos"]),
        "saldo": lambda r: (-r["saldo"], -r["jogos"]),
        "media_total": lambda r: (-r["media_total"], -r["jogos"]),
        "nome": lambda r: r["player"].lower(),
    }
    rows.sort(key=keys.get(order, keys["jogos"]))
    return rows


def player_names(session, term=None, limit=300):
    pm = _per_player_rows()
    q = select(pm.c.player).where(pm.c.player.isnot(None)).distinct().order_by(pm.c.player)
    if term:
        q = q.where(func.lower(pm.c.player).like(f"%{term.lower()}%"))
    return [r[0] for r in session.execute(q.limit(limit)).all()]


def list_matches(session, statuses, player=None, room=None, page=1, per_page=50, newest_first=True):
    conds = [Match.status.in_(statuses)]
    if "finished" in statuses and len(statuses) == 1:
        conds = [finished_filter()]
    if player:
        like = f"%{player.lower()}%"
        conds.append((func.lower(Match.player_a).like(like)) | (func.lower(Match.player_b).like(like)))
    if room:
        conds.append(Match.stream_name == room)
    total = session.execute(select(func.count()).select_from(Match).where(and_(*conds))).scalar() or 0
    order = Match.start_date.desc() if newest_first else Match.start_date.asc()
    rows = (
        session.query(Match).filter(and_(*conds)).order_by(order)
        .offset((page - 1) * per_page).limit(per_page).all()
    )
    return rows, total


def rooms(session):
    return [r[0] for r in session.execute(
        select(Match.stream_name).where(Match.stream_name.isnot(None)).distinct().order_by(Match.stream_name)
    ).all()]


def overview(session):
    total_finished = session.execute(select(func.count()).select_from(Match).where(finished_filter())).scalar() or 0
    now = utcnow()
    live = (session.query(Match).filter(Match.status == "live", Match.start_date >= now - timedelta(minutes=40))
            .order_by(Match.start_date).all())
    upcoming = (session.query(Match).filter(Match.status == "scheduled", Match.start_date >= now - timedelta(minutes=20))
                .order_by(Match.start_date).limit(10).all())
    recent, _ = list_matches(session, ["finished"], per_page=15)
    ranking = players_ranking(session, min_games=20, order="aproveitamento")[:10]
    last = session.execute(select(func.max(Match.updated_at))).scalar()
    since = session.execute(select(func.min(Match.start_date)).where(finished_filter())).scalar()
    return {
        "total_finished": total_finished,
        "total_players": len(player_names(session, limit=100000)),
        "last_update": last,
        "first_match": since,
        "live": live,
        "upcoming": upcoming,
        "recent": recent,
        "top": ranking,
    }


def player_detail(session, name):
    """Resumo completo de um jogador: total, em casa/fora, forma recente e ultimas partidas."""
    matches = (
        session.query(Match).filter(finished_filter(), (Match.player_a == name) | (Match.player_b == name))
        .order_by(Match.start_date.desc()).all()
    )
    total, home, away = empty_row(), empty_row(), empty_row()
    form = []
    for m in matches:
        is_home = m.player_a == name
        gf, ga = (m.score_a, m.score_b) if is_home else (m.score_b, m.score_a)
        add_match(total, gf, ga)
        add_match(home if is_home else away, gf, ga)
        if len(form) < 10:
            form.append("V" if gf > ga else "D" if gf < ga else "E")
    official = session.query(PlayerOfficialStats).filter(func.lower(PlayerOfficialStats.name) == name.lower()).first()
    official_data = json.loads(official.payload) if official else None
    return {
        "name": name, "total": derive(total), "home": derive(home), "away": derive(away),
        "form": form, "matches": matches[:30], "official": official_data,
    }


def head_to_head(session, a, b):
    matches = (
        session.query(Match).filter(
            finished_filter(),
            ((Match.player_a == a) & (Match.player_b == b)) | ((Match.player_a == b) & (Match.player_b == a)),
        ).order_by(Match.start_date.desc()).all()
    )
    sa, sb = empty_row(), empty_row()
    home_a = empty_row()
    for m in matches:
        a_home = m.player_a == a
        ga, gb = (m.score_a, m.score_b) if a_home else (m.score_b, m.score_a)
        add_match(sa, ga, gb)
        add_match(sb, gb, ga)
        if a_home:
            add_match(home_a, ga, gb)
    return {"a": a, "b": b, "matches": matches, "sum_a": derive(sa), "sum_b": derive(sb), "home_a": derive(home_a)}


def known_finished_ids(session, hours=72):
    since = utcnow() - timedelta(hours=hours)
    rows = session.execute(select(Match.external_id).where(Match.status == "finished", Match.start_date >= since)).all()
    return [r[0] for r in rows]


def match_result(m):
    return result_for_home(m.score_a, m.score_b) if m.score_a is not None and m.score_b is not None else None


def confrontos_table(session, a=None, b=None, page=1, per_page=50):
    """Todos os confrontos (jogador da casa x adversario) com totais. Filtros opcionais por nome."""
    conds = [finished_filter(), Match.player_a.isnot(None), Match.player_b.isnot(None)]
    if a:
        conds.append(func.lower(Match.player_a).like(f"%{a.lower()}%"))
    if b:
        conds.append(func.lower(Match.player_b).like(f"%{b.lower()}%"))
    sub = (
        select(
            Match.player_a.label("a"), Match.player_b.label("b"),
            func.count().label("jogos"),
            func.sum(case((Match.score_a > Match.score_b, 1), else_=0)).label("v"),
            func.sum(case((Match.score_a < Match.score_b, 1), else_=0)).label("d"),
            func.sum(case((Match.score_a == Match.score_b, 1), else_=0)).label("e"),
            func.sum(Match.score_a).label("gf"), func.sum(Match.score_b).label("ga"),
        ).where(and_(*conds)).group_by(Match.player_a, Match.player_b)
    ).subquery()
    total = session.execute(select(func.count()).select_from(sub)).scalar() or 0
    rows = session.execute(
        select(sub).order_by(func.lower(sub.c.a), func.lower(sub.c.b)).offset((page - 1) * per_page).limit(per_page)
    ).all()
    out = []
    for r in rows:
        m = r._mapping
        row = {"a": m["a"], "b": m["b"]}
        row.update({k: int(m[k]) for k in ("jogos", "v", "d", "e", "gf", "ga")})
        out.append(derive(row))
    return out, total


def totals(session):
    """Numeros dos cartoes da pagina de downloads."""
    total = session.execute(select(func.count()).select_from(Match).where(finished_filter())).scalar() or 0
    players = len(player_names(session, limit=1000000))
    pairs = session.execute(
        select(func.count()).select_from(
            select(Match.player_a, Match.player_b).where(finished_filter()).distinct().subquery()
        )
    ).scalar() or 0
    return {"matches": total, "players": players, "pairs": pairs}
