from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from integration.plaid_service import PlaidPlatformService, PlaidServiceError
from integration.plaid_webhook import InvalidWebhook, verify_plaid_webhook, webhook_digest


def create_plaid_webhook_router(service_dependency) -> APIRouter:
    router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

    @router.post("/plaid", status_code=202)
    async def plaid_webhook(request: Request,
                            service: PlaidPlatformService = Depends(service_dependency)):
        signed = request.headers.get("Plaid-Verification")
        if not signed:
            raise HTTPException(401, "Webhook signature required.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 256_000:
                raise HTTPException(413, "Invalid webhook size.")
            body.extend(chunk)
        if not body:
            raise HTTPException(413, "Invalid webhook size.")
        try:
            event = await run_in_threadpool(verify_plaid_webhook, bytes(body), signed, service.webhook_key)
            accepted = await run_in_threadpool(service.handle_webhook, event, webhook_digest(signed))
            return {"accepted": accepted}
        except InvalidWebhook as exc:
            raise HTTPException(401, "Webhook verification failed.") from exc
        except PlaidServiceError as exc:
            raise HTTPException(exc.status_code, detail={"code": exc.code}) from exc
        except Exception as exc:
            raise HTTPException(503, "Webhook processing failed.") from exc

    return router
