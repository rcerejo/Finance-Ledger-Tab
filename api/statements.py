"""Bounded, authenticated statement uploads without multipart dependencies."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from contracts.platform import AuthenticatedUser
from ingestion.tenant_importer import MAX_STATEMENT_BYTES, StatementImportError, TenantStatementImporter
from security.auth import csrf_authenticated_user


def _error(status: int, code: str) -> HTTPException:
    return HTTPException(status, detail={"code": code})


def create_statements_router(importer_dependency) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["statements"])

    @router.post("/accounts/{account_id}/statements")
    async def upload_statement(
        account_id: UUID,
        request: Request,
        user: AuthenticatedUser = Depends(csrf_authenticated_user),
        importer: TenantStatementImporter = Depends(importer_dependency),
    ):
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        file_format = {"application/pdf": "pdf", "text/csv": "csv"}.get(media_type)
        if file_format is None or request.headers.get("content-encoding", "identity").lower() != "identity":
            raise _error(415, "UNSUPPORTED_STATEMENT_FORMAT")
        length = request.headers.get("content-length")
        if length is not None:
            if not length.isascii() or not length.isdecimal() or len(length) > 20:
                raise _error(400, "INVALID_CONTENT_LENGTH")
            if int(length) > MAX_STATEMENT_BYTES:
                raise _error(413, "STATEMENT_TOO_LARGE")

        content = bytearray()
        try:
            async for chunk in request.stream():
                if len(chunk) > MAX_STATEMENT_BYTES - len(content):
                    raise _error(413, "STATEMENT_TOO_LARGE")
                content.extend(chunk)
        except ClientDisconnect:
            raise _error(400, "STATEMENT_UPLOAD_INTERRUPTED") from None
        if length is not None and int(length) != len(content):
            raise _error(400, "INVALID_CONTENT_LENGTH")

        try:
            result = await run_in_threadpool(importer.import_statement, user, account_id, file_format, bytes(content))
        except LookupError:
            raise _error(404, "ACCOUNT_NOT_FOUND") from None
        except StatementImportError as exc:
            raise _error(exc.status_code, str(exc)) from None
        except SQLAlchemyError:
            raise _error(503, "STATEMENT_IMPORT_UNAVAILABLE") from None
        return {"statement": result}

    return router
