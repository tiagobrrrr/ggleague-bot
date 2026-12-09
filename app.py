"""ggleague - servidor Flask: recebe os dados do coletor, guarda no banco e mostra o dashboard."""
import hmac
import math
import os
from datetime import timezone
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from flask import Flask, abort, jsonify, render_template, request, send_file

import data_analyzer as da
import excel_exporter as xl
from ingest import ingest_texts, upsert_matches, upsert_participants
from models import init_db, session_scope

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
BRT = ZoneInfo("America/Sao_Paulo")
PER_PAGE = 50
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

init_db()


@app.template_filter("brt")
def brt_filter(dt, fmt="%d/%m/%Y %H:%M"):
    if not dt:
        return "-"
    return dt.replace(tzinfo=timezone.utc).astimezone(BRT).strftime(fmt)


@app.context_processor
def helpers():
    def page_url(p):
        args = request.args.to_dict()
        args["page"] = p
        return request.path + "?" + urlencode(args)
    return {"page_url": page_url}


def _page():
    try:
        return max(1, int(request.args.get("page", 1)))
    except ValueError:
        return 1


def _check_key():
    expected = os.environ.get("WEBHOOK_KEY", "")
    given = request.headers.get("X-Webhook-Key", "")
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        abort(401)


# ------------------------------------------------------------------ paginas
@app.route("/")
def index():
    with session_scope() as s:
        return render_template("index.html", **da.overview(s))


@app.route("/matches")
def matches():
    player, room, page = request.args.get("player", "").strip(), request.args.get("room", ""), _page()
    with session_scope() as s:
        rows, total = da.list_matches(s, ["finished"], player=player or None, room=room or None,
                                      page=page, per_page=PER_PAGE)
        rooms = da.rooms(s)
    return render_template("matches.html", rows=rows, total=total, page=page,
                           pages=max(1, math.ceil(total / PER_PAGE)), player=player, room=room, rooms=rooms)


@app.route("/players")
def players():
    search = request.args.get("q", "").strip()
    order = request.args.get("order", "jogos")
    try:
        min_games = max(0, int(request.args.get("min", 0)))
    except ValueError:
        min_games = 0
    with session_scope() as s:
        rows = da.players_ranking(s, search=search or None, min_games=min_games, order=order)
    return render_template("players.html", rows=rows, q=search, order=order, min_games=min_games)


@app.route("/statistics")
def statistics():
    name = request.args.get("player", "").strip()
    if not name:
        return render_template("player.html", detail=None, names=[])
    with session_scope() as s:
        detail = da.player_detail(s, name)
    return render_template("player.html", detail=detail, names=[])


@app.route("/head-to-head")
def head_to_head():
    a = request.args.get("a", "").strip()
    b = request.args.get("b", "").strip()
    page = _page()
    with session_scope() as s:
        names = da.player_names(s)
        detail = da.head_to_head(s, a, b) if a and b else None
        if detail is not None and not detail["matches"]:
            detail = None
        rows, total = da.confrontos_table(s, a or None, b or None, page=page, per_page=PER_PAGE)
        files = xl.h2h_pages_info(s)
    return render_template("h2h.html", detail=detail, a=a, b=b, names=names, rows=rows, total=total, page=page,
                           pages=max(1, math.ceil(total / PER_PAGE)), files=files, page_size=xl.PAGE_SIZE)


# ---------------------------------------------------------------- downloads
@app.route("/downloads")
def downloads():
    with session_scope() as s:
        match_files, total = xl.matches_pages_info(s)
        h2h_files = xl.h2h_pages_info(s)
        counts = da.totals(s)
    return render_template("downloads.html", match_files=match_files, h2h_files=h2h_files, counts=counts,
                           page_size=xl.PAGE_SIZE)


@app.route("/download/excel/matches")
def download_matches():
    with session_scope() as s:
        buf, page, pages = xl.build_matches_workbook(s, _page())
    return send_file(buf, mimetype=XLSX, as_attachment=True, download_name=xl.filename("partidas", page, pages))


@app.route("/download/excel/h2h")
def download_h2h():
    with session_scope() as s:
        buf, page, pages = xl.build_h2h_workbook(s, _page())
    return send_file(buf, mimetype=XLSX, as_attachment=True, download_name=xl.filename("confrontos", page, pages))


@app.route("/download/excel/graficos")
@app.route("/download/excel/stats")
def download_graficos():
    with session_scope() as s:
        buf = xl.build_graficos_workbook(s)
    return send_file(buf, mimetype=XLSX, as_attachment=True, download_name=xl.filename("graficos"))


# ------------------------------------------------------------------- upload
def _decode(raw):
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return ""


@app.route("/upload", methods=["GET", "POST"])
def upload():
    if request.method == "GET":
        return render_template("upload.html", report=None, error=None)
    expected = os.environ.get("WEBHOOK_KEY", "")
    given = request.form.get("key", "")
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        return render_template("upload.html", report=None, error="Chave incorreta."), 401
    texts = [_decode(f.read()) for f in request.files.getlist("files") if f and f.filename]
    pasted = request.form.get("texto", "").strip()
    if pasted:
        texts.append(pasted)
    if not texts:
        return render_template("upload.html", report=None, error="Envie ao menos um arquivo ou cole o JSON."), 400
    with session_scope() as s:
        report = ingest_texts(s, texts)
    return render_template("upload.html", report=report, error=None)


# ---------------------------------------------------------------------- API
@app.route("/api/ping")
def ping():
    return "ok"


@app.route("/api/status")
def status():
    with session_scope() as s:
        data = da.overview(s)
    return jsonify(
        finished=data["total_finished"], players=data["total_players"], live=len(data["live"]),
        upcoming=len(data["upcoming"]),
        last_update=data["last_update"].isoformat() + "Z" if data["last_update"] else None,
    )


@app.route("/api/known-ids")
def known_ids():
    _check_key()
    try:
        hours = min(max(int(request.args.get("hours", 72)), 1), 24 * 30)
    except ValueError:
        hours = 72
    with session_scope() as s:
        ids = da.known_finished_ids(s, hours)
    return jsonify(ids=ids)


@app.route("/webhook/ingest", methods=["POST"])
def ingest():
    _check_key()
    payload = request.get_json(silent=True) or {}
    result = {}
    with session_scope() as s:
        for source in ("past", "live", "upcoming"):
            if payload.get(source):
                result[source] = upsert_matches(s, payload[source], source)
        if payload.get("participants"):
            result["participants"] = upsert_participants(s, payload["participants"])
    return jsonify(ok=True, **result)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)
