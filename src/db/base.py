from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy import Computed

class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""
    pass

@compiles(JSONB, "sqlite")
def compile_jsonb_sqlite(element, compiler, **kw):
    return "JSON"

@compiles(TSVECTOR, "sqlite")
def compile_tsvector_sqlite(element, compiler, **kw):
    return "TEXT"

@compiles(Computed, "sqlite")
def compile_computed_sqlite(element, compiler, **kw):
    # If it is a full text search vector compilation, return a dummy text column
    sqltext = compiler.sql_compiler.process(element.sqltext, **kw)
    if "TO_TSVECTOR" in sqltext or "to_tsvector" in sqltext:
        return "GENERATED ALWAYS AS ('') STORED"
    return f"GENERATED ALWAYS AS ({sqltext}) STORED"
