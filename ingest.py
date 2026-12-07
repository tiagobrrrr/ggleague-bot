"""Normaliza o JSON do GG League e grava no banco (equivalente ao web_scraper do gtleagues-bot)."""
import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from models import Match, PlayerOfficialStats, utcnow

RANK = {"scheduled": 0, "live": 1, "finished": 2}

STATUS_MAP = {
    "match_ended": "finished", "ended": "finished", "finished": "finished",
    "closed": "finished", "complete": "finished", "completed": "finished",
    "live": "live", "inplay": "live", "in_play": "live", "match_live": "live", "running": "live",
    "scheduled": "scheduled", "upcoming": "scheduled", "not_started": "scheduled",
    "match_scheduled": "scheduled",
}
DEFAULT_BY_SOURCE = {"past": "finished", "live": "live", "upcoming": "scheduled"}

# So aceita partidas cujo torneio contenha este texto (quando o JSON traz tournamentName)
TOURNAMENT_FILTER = (os.environ.get("GG_TOURNAMENT", "GG League") or "").strip().lower()


def parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def to_int(value):
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        return None


def clean(value, size):
    return None if value is None else str(value).strip()[:size]


def normalize_match(raw, source):
    """Converte um item bruto (past/live/upcoming) no formato da tabela matches."""
    if not isinstance(raw, dict) or not raw.get("externalId"):
        return None
    tournament = raw.get("tournamentName")
    if tournament and TOURNAMENT_FILTER and TOURNAMENT_FILTER not in str(tournament).lower():
        return None
    start = parse_dt(raw.get("startDate"))
    if start is None:
        return None

    raw_status = str(raw.get("matchStatus") or raw.get("status") or "").strip().lower()
    status = STATUS_MAP.get(raw_status) or DEFAULT_BY_SOURCE.get(source)
    if status is None:  # origem "auto" (upload): decide pelo placar
        has_score = to_int(raw.get("teamAScore")) is not None and to_int(raw.get("teamBScore")) is not None
        status = "finished" if has_score else "scheduled"

    return {
        "external_id": clean(raw["externalId"], 32),
        "start_date": start,
        "status": status,
        "is_cancelled": bool(raw.get("isCancelled", False)),
        "stream_name": clean(raw.get("streamName"), 32),
        "tournament": clean(tournament, 80),
        "team_a": clean(raw.get("teamAName"), 64),
        "team_b": clean(raw.get("teamBName"), 64),
        "player_a": clean(raw.get("participantAName"), 64),
        "player_b": clean(raw.get("participantBName"), 64),
        "score_a": to_int(raw.get("teamAScore")),
        "score_b": to_int(raw.get("teamBScore")),
    }


def upsert_matches(session, items, source):
    """Insere ou atualiza partidas. Nunca rebaixa o status (finished > live > scheduled)."""
    normalized, valid = {}, 0
    for raw in items or []:
        n = normalize_match(raw, source)
        if not n:
            continue
        valid += 1
        prev = normalized.get(n["external_id"])
        if prev is None or RANK[n["status"]] >= RANK[prev["status"]]:
            normalized[n["external_id"]] = n  # repetidas no mesmo envio: vale a mais avancada (e a ultima)

    result = {"new": 0, "updated": 0, "ignored": 0, "skipped": len(items or []) - valid,
              "dup_in_batch": valid - len(normalized)}
    ids = list(normalized)
    existing = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for m in session.query(Match).filter(Match.external_id.in_(chunk)):
            existing[m.external_id] = m

    for ext_id, n in normalized.items():
        m = existing.get(ext_id)
        if m is None:
            session.add(Match(**n))
            result["new"] += 1
            continue
        if RANK[n["status"]] < RANK[m.status]:
            result["ignored"] += 1
            continue
        changed = False
        for key, value in n.items():
            if key == "external_id":
                continue
            if value is None and key in ("score_a", "score_b"):
                continue  # nao apaga placar ja conhecido
            if getattr(m, key) != value:
                setattr(m, key, value)
                changed = True
        result["updated" if changed else "ignored"] += 1
    return result


def upsert_participants(session, items):
    """Guarda as estatisticas oficiais por jogador (substitui a linha anterior)."""
    count = 0
    for raw in items or []:
        if not isinstance(raw, dict) or raw.get("participantId") is None or not raw.get("participantName"):
            continue
        pid = int(raw["participantId"])
        row = session.get(PlayerOfficialStats, pid)
        if row is None:
            row = PlayerOfficialStats(participant_id=pid)
            session.add(row)
        row.name = clean(raw["participantName"], 64)
        row.matches_played = to_int(raw.get("matchesPlayed"))
        try:
            row.win_pct = None if raw.get("matchesWinPct") is None else float(raw["matchesWinPct"])
        except (TypeError, ValueError):
            row.win_pct = None
        row.payload = json.dumps(raw, ensure_ascii=False)
        row.updated_at = utcnow()
        count += 1
    return {"players": count}


# ------------------------------------------------------------------ upload manual
def extract_json_documents(text):
    """Le um texto com um ou mais JSONs (listas ou objetos), mesmo separados por linhas de '#' ou texto solto."""
    text = (text or "").lstrip("\ufeff")
    decoder = json.JSONDecoder()
    docs, i, n = [], 0, len(text)
    while i < n:
        starts = [p for p in (text.find("[", i), text.find("{", i)) if p != -1]
        if not starts:
            break
        pos = min(starts)
        try:
            obj, end = decoder.raw_decode(text, pos)
            docs.append(obj)
            i = end
        except ValueError:
            i = pos + 1
    return docs


def split_items(docs):
    """Separa partidas (tem externalId) de estatisticas de jogadores (tem participantId)."""
    matches, participants = [], []

    def visit(obj):
        if isinstance(obj, list):
            for x in obj:
                visit(x)
        elif isinstance(obj, dict):
            if obj.get("externalId"):
                matches.append(obj)
            elif obj.get("participantId") is not None and obj.get("participantName"):
                participants.append(obj)
            else:
                for v in obj.values():
                    if isinstance(v, (list, dict)):
                        visit(v)

    for d in docs:
        visit(d)
    return matches, participants


def ingest_texts(session, texts):
    """Processa o conteudo de arquivos enviados: grava, descarta repetidas e avisa sobre lacunas."""
    docs = []
    for t in texts:
        docs += extract_json_documents(t)
    matches, participants = split_items(docs)
    report = {"json_blocks": len(docs), "matches_found": len(matches), "participants_found": len(participants),
              "matches": None, "participants": None, "gap": None}
    if matches:
        norm = [normalize_match(m, "auto") for m in matches]
        starts = [n["start_date"] for n in norm if n and n["status"] == "finished" and not n["is_cancelled"]]
        first = min(starts) if starts else None
        last_before = session.execute(
            select(func.max(Match.start_date)).where(Match.status == "finished", Match.is_cancelled.is_(False))
        ).scalar()
        report["matches"] = upsert_matches(session, matches, "auto")
        if last_before and first and first > last_before + timedelta(minutes=20):
            report["gap"] = {"from": last_before, "to": first,
                             "hours": round((first - last_before).total_seconds() / 3600, 1)}
    if participants:
        report["participants"] = upsert_participants(session, participants)
    return report
