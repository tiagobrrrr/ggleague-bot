"""Modelos e conexao com o banco (CockroachDB em producao, SQLite para testes locais)."""
import os
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Text, create_engine
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker

Base = declarative_base()


def utcnow():
    """Data/hora UTC sem fuso (e assim que o banco guarda)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def database_url():
    url = (os.environ.get("DATABASE_URL") or "sqlite:///ggleague.db").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    # CockroachDB precisa do dialeto proprio (sqlalchemy-cockroachdb)
    if url.startswith("postgresql://") and ("cockroachlabs" in url or ":26257" in url):
        url = "cockroachdb://" + url[len("postgresql://"):]
    return url


_url = database_url()
_kwargs = {"pool_pre_ping": True, "pool_recycle": 300}
if _url.startswith("sqlite"):
    _kwargs = {"connect_args": {"check_same_thread": False}}
engine = create_engine(_url, **_kwargs)
SessionLocal = scoped_session(sessionmaker(bind=engine, autoflush=False, expire_on_commit=False))


@contextmanager
def session_scope():
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


class Match(Base):
    """Uma partida. A chave e o externalId da plataforma (ex.: FI227061226)."""
    __tablename__ = "matches"

    external_id = Column(String(32), primary_key=True)
    start_date = Column(DateTime, nullable=False, index=True)  # UTC
    status = Column(String(16), nullable=False, index=True)    # scheduled | live | finished
    is_cancelled = Column(Boolean, nullable=False, default=False)
    stream_name = Column(String(32))                           # sala (Esoccer 1..4)
    tournament = Column(String(80))
    team_a = Column(String(64))
    team_b = Column(String(64))
    player_a = Column(String(64), index=True)                  # jogador "da casa"
    player_b = Column(String(64), index=True)
    score_a = Column(Integer)
    score_b = Column(Integer)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class PlayerOfficialStats(Base):
    """Estatisticas oficiais da plataforma (/participant/fifa), uma linha por jogador."""
    __tablename__ = "player_official_stats"

    participant_id = Column(Integer, primary_key=True, autoincrement=False)
    name = Column(String(64), nullable=False, index=True)
    matches_played = Column(Integer)
    win_pct = Column(Float)
    payload = Column(Text, nullable=False)                     # JSON completo
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


def init_db():
    Base.metadata.create_all(engine)
