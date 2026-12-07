import os
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.ext.declarative import declarative_base
from dotenv import load_dotenv

load_dotenv()

def create_db_engine():
    raw_db_url = os.getenv("SUPABASE_DB_URL")
    if not raw_db_url or "your_project_ref" in raw_db_url or "[YOUR-SUPABASE-PASSWORD]" in raw_db_url or not raw_db_url.strip():
        raise RuntimeError("SUPABASE_DB_URL is not configured in .env")

    pg_engine = create_engine(
        raw_db_url.strip(),
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args={"connect_timeout": 10},
    )
    with pg_engine.connect() as conn:
        pass
    return pg_engine

engine = create_db_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# Dependency to get DB session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
