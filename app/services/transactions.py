from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import TextClause


_TRANSACTION_HAS_DML = "transaction_has_dml"


@event.listens_for(Session, "before_flush")
def _remember_flushed_dml(session: Session, *_args) -> None:
    if session.new or session.dirty or session.deleted:
        session.info[_TRANSACTION_HAS_DML] = True


@event.listens_for(Session, "do_orm_execute")
def _remember_explicit_dml(execute_state) -> None:
    # TextClause does not expose a reliable read/write classification. Treat it
    # conservatively so a raw UPDATE can never be mistaken for a read snapshot.
    if (
        execute_state.is_insert
        or execute_state.is_update
        or execute_state.is_delete
        or isinstance(execute_state.statement, TextClause)
    ):
        execute_state.session.info[_TRANSACTION_HAS_DML] = True


@event.listens_for(Session, "after_transaction_end")
def _forget_completed_transaction(session: Session, transaction) -> None:
    if transaction.parent is None:
        session.info.pop(_TRANSACTION_HAS_DML, None)


@asynccontextmanager
async def commit_or_rollback(db: AsyncSession) -> AsyncIterator[None]:
    try:
        yield
        await db.commit()
    except Exception:
        await db.rollback()
        raise


async def end_read_transaction_before_io(db: AsyncSession) -> None:
    """Release a read snapshot without committing unrelated caller writes."""
    if (
        db.new
        or db.dirty
        or db.deleted
        or db.info.get(_TRANSACTION_HAS_DML, False)
    ):
        raise RuntimeError(
            "cannot cross an external I/O boundary with pending database writes"
        )
    if not db.in_transaction():
        return
    # This transaction is proven read-only, so rollback only releases its
    # snapshot. Callers copy identifiers and re-read mutable records after I/O.
    await db.rollback()
