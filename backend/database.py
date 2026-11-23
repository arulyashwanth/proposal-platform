import os
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.ext.declarative import declarative_base
from dotenv import load_dotenv

load_dotenv()

def create_db_engine():
    raw_db_url = os.getenv("SUPABASE_DB_URL")
    if raw_db_url and "your_project_ref" not in raw_db_url and "[YOUR-SUPABASE-PASSWORD]" not in raw_db_url and raw_db_url.strip():
        try:
            pg_engine = create_engine(
                raw_db_url.strip(),
                pool_pre_ping=True,
                pool_recycle=300,
                connect_args={"connect_timeout": 3}
            )
            with pg_engine.connect() as conn:
                pass
            return pg_engine
        except Exception as e:
            print(f"[DATABASE] Supabase unreachable ({e}). Falling back to local SQLite.")
            
    db_file = Path(__file__).parent / "mekatron.db"
    return create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
    )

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
