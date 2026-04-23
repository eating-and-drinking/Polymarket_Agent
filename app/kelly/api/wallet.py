"""Read-only Kelly wallet and onboarding API endpoints."""

from __future__ import annotations

from typing import Any, Protocol, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.endpoints.hyperliquid_auth import HLUser, get_current_hl_user
from app.kelly.schemas.wallet import (
    KellyAssetsResponse,
    KellyGeneralSettingsResponse,
    KellyGeneralSettingsUpdateRequest,
    KellyHistoryResponse,
    KellyHistorySummaryResponse,
    KellyOnboardingResponse,
    KellyOrderPreviewRequest,
    KellyOrderPreviewResponse,
    KellySessionSignerSignatureResponse,
    KellyTelegramBindRequest,
    KellyTelegramBindStartResponse,
    KellyTelegramBindingResponse,
    KellyTelegramConfirmRequest,
    KellyTelegramPreferencesResponse,
    KellyTelegramPreferencesUpdateRequest,
    KellyWalletListResponse,
    KellyWithdrawRequest,
    KellyWithdrawResponse,
    KellyWalletResponse,
)

class KellyWalletServiceProtocol(Protocol):
    async def get_wallet_view(self, user_id: int) -> dict[str, Any]: ...
    async def get_wallet_list_view(self, user_id: int) -> dict[str, Any]: ...
    async def activate_wallet_binding(self, user_id: int, binding_id: int) -> dict[str, Any]: ...
    async def get_general_settings_view(self, user_id: int) -> dict[str, Any]: ...
    async def update_general_settings(
        self,
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...
    async def get_history_view(
        self,
        user_id: int,
        *,
        event_type: str | None = None,
        status: str | None = None,
        wallet_binding_id: int | None = None,
        date_range: str = "all",
        limit: int = 50,
    ) -> dict[str, Any]: ...
    async def get_history_summary_view(self, user_id: int) -> dict[str, Any]: ...
    async def export_history_csv(
        self,
        user_id: int,
        *,
        event_type: str | None = None,
        status: str | None = None,
        wallet_binding_id: int | None = None,
        date_range: str = "all",
    ) -> str: ...
    async def get_telegram_binding_view(self, user_id: int) -> dict[str, Any]: ...
    async def start_telegram_binding(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def confirm_telegram_binding(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def delete_telegram_binding(self, user_id: int) -> dict[str, Any]: ...
    async def get_telegram_preferences_view(self, user_id: int) -> dict[str, Any]: ...
    async def update_telegram_preferences(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def get_onboarding_view(self, user_id: int) -> dict[str, Any]: ...
    async def get_assets_view(self, user_id: int) -> dict[str, Any]: ...
    async def request_approval_for_user(self, user_id: int) -> dict[str, Any]: ...
    async def request_activate_funds_for_user(self, user_id: int) -> dict[str, Any]: ...
    async def refresh_execution_authorization_for_user(self, user_id: int) -> dict[str, Any]: ...
    async def get_session_signer_request_for_user(self, user_id: int) -> dict[str, Any]: ...
    async def request_withdrawal_for_user(
        self,
        user_id: int,
        *,
        destination_address: str,
        amount_usdc: float,
    ) -> dict[str, Any]: ...
    async def preview_order_signature_for_user(
        self,
        user_id: int,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str = "BUY",
    ) -> dict[str, Any]: ...
    async def preview_order_signature(
        self,
        polymarket_account_id: int,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str = "BUY",
    ) -> dict[str, Any]: ...

_ImportedKellyWalletService: Any
try:
    from app.kelly.services.wallet.wallet import KellyWalletService as _ImportedKellyWalletService
except ImportError:
    _ImportedKellyWalletService = None


router = APIRouter(tags=["Kelly-钱包"])


async def get_wallet_service() -> KellyWalletServiceProtocol:
    """Temporary dependency seam for Task 2 tests and later Task 3 wiring."""

    if _ImportedKellyWalletService is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_wallet_service_unavailable",
        )

    try:
        return cast(KellyWalletServiceProtocol, _ImportedKellyWalletService())
    except TypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_wallet_service_unavailable",
        ) from exc


def _translate_wallet_error(exc: Exception) -> HTTPException:
    """Keep the router thin while returning stable Kelly onboarding API errors."""

    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, ValueError):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    if isinstance(exc, NotImplementedError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_wallet_service_unavailable",
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="kelly_onboarding_api_error",
    )


@router.get("/wallet", response_model=KellyWalletResponse)
async def get_wallet(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return the current user's Kelly wallet binding projection."""

    try:
        return await wallet_service.get_wallet_view(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/wallets", response_model=KellyWalletListResponse)
async def get_wallets(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return the current user's Kelly wallet binding list."""

    try:
        return await wallet_service.get_wallet_list_view(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/wallets/{binding_id}/activate", response_model=KellyAssetsResponse)
async def activate_wallet(
    binding_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Switch the active Kelly wallet for the assets panel."""

    try:
        return await wallet_service.activate_wallet_binding(int(current_user.id), binding_id)
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/onboarding", response_model=KellyOnboardingResponse)
async def get_onboarding(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return the current user's Kelly onboarding projection."""

    try:
        return await wallet_service.get_onboarding_view(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/settings/assets", response_model=KellyAssetsResponse)
async def get_settings_assets(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return the Kelly settings assets overview for the current user."""

    try:
        return await wallet_service.get_assets_view(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/settings/general", response_model=KellyGeneralSettingsResponse)
async def get_settings_general(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return the Kelly general settings for the current user."""

    try:
        return await wallet_service.get_general_settings_view(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.put("/settings/general", response_model=KellyGeneralSettingsResponse)
async def update_settings_general(
    payload: KellyGeneralSettingsUpdateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Update the Kelly general settings for the current user."""

    try:
        return await wallet_service.update_general_settings(int(current_user.id), payload.model_dump())
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/history", response_model=KellyHistoryResponse)
async def get_history(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
    event_type: str | None = Query(None, alias="type"),
    status_filter: str | None = Query(None, alias="status"),
    wallet_binding_id: int | None = Query(None),
    date_range: str = Query("all"),
    limit: int = Query(50, ge=1, le=200),
):
    """Return the unified Kelly history feed for the current user."""

    try:
        return await wallet_service.get_history_view(
            int(current_user.id),
            event_type=event_type,
            status=status_filter,
            wallet_binding_id=wallet_binding_id,
            date_range=date_range,
            limit=limit,
        )
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/history/summary", response_model=KellyHistorySummaryResponse)
async def get_history_summary(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return summary metrics for the Kelly history section."""

    try:
        return await wallet_service.get_history_summary_view(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/history/export")
async def export_history_csv(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
    event_type: str | None = Query(None, alias="type"),
    status_filter: str | None = Query(None, alias="status"),
    wallet_binding_id: int | None = Query(None),
    date_range: str = Query("all"),
):
    """Export the Kelly transaction history as CSV for the current user."""

    try:
        content = await wallet_service.export_history_csv(
            int(current_user.id),
            event_type=event_type,
            status=status_filter,
            wallet_binding_id=wallet_binding_id,
            date_range=date_range,
        )
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=kelly-transaction-history.csv"},
        )
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/telegram", response_model=KellyTelegramBindingResponse)
async def get_telegram_binding(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return Telegram binding state for the current Kelly user."""

    try:
        return await wallet_service.get_telegram_binding_view(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/telegram/bind", response_model=KellyTelegramBindStartResponse)
async def start_telegram_binding(
    payload: KellyTelegramBindRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Start Telegram binding and return a deep link token."""

    try:
        return await wallet_service.start_telegram_binding(int(current_user.id), payload.model_dump())
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/telegram/confirm", response_model=KellyTelegramBindingResponse)
async def confirm_telegram_binding(
    payload: KellyTelegramConfirmRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Confirm Telegram binding with a previously generated bind token."""

    try:
        return await wallet_service.confirm_telegram_binding(int(current_user.id), payload.model_dump())
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.delete("/telegram/bind", response_model=KellyTelegramBindingResponse)
async def delete_telegram_binding(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Remove Telegram binding for the current Kelly user."""

    try:
        return await wallet_service.delete_telegram_binding(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/telegram/preferences", response_model=KellyTelegramPreferencesResponse)
async def get_telegram_preferences(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return Telegram notification preferences for the current Kelly user."""

    try:
        return await wallet_service.get_telegram_preferences_view(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.put("/telegram/preferences", response_model=KellyTelegramPreferencesResponse)
async def update_telegram_preferences(
    payload: KellyTelegramPreferencesUpdateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Update Telegram notification preferences for the current Kelly user."""

    try:
        return await wallet_service.update_telegram_preferences(int(current_user.id), payload.model_dump())
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/onboarding/approval", response_model=KellyOnboardingResponse)
async def request_onboarding_approval(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Trigger the narrow approval-only write path for the current user."""

    try:
        return await wallet_service.request_approval_for_user(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/onboarding/activate-funds", response_model=KellyOnboardingResponse)
async def request_activate_funds(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Trigger the controlled activate-funds path for the current user."""

    try:
        return await wallet_service.request_activate_funds_for_user(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/onboarding/withdraw", response_model=KellyWithdrawResponse)
async def request_withdrawal(
    payload: KellyWithdrawRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Transfer USDC out from the current Kelly safe to a destination address."""

    try:
        return await wallet_service.request_withdrawal_for_user(
            int(current_user.id),
            destination_address=payload.destination_address,
            amount_usdc=payload.amount_usdc,
        )
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/onboarding/authorization/refresh", response_model=KellyOnboardingResponse)
async def refresh_execution_authorization(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Refresh Kelly execution authorization state from Privy Session Signer status."""

    try:
        return await wallet_service.refresh_execution_authorization_for_user(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.get("/onboarding/authorization/signature", response_model=KellySessionSignerSignatureResponse)
async def get_execution_authorization_signature(
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Return backend-generated addSessionSigners payload for the current user's Kelly wallet."""

    try:
        return await wallet_service.get_session_signer_request_for_user(int(current_user.id))
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/onboarding/{polymarket_account_id}/order-preview", response_model=KellyOrderPreviewResponse)
async def preview_order_signature(
    polymarket_account_id: int,
    payload: KellyOrderPreviewRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Build a local signed-order preview without posting a real order."""
    del current_user

    try:
        return await wallet_service.preview_order_signature(
            polymarket_account_id,
            token_id=payload.token_id,
            price=payload.price,
            size=payload.size,
            side=payload.side,
        )
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc


@router.post("/onboarding/order-preview", response_model=KellyOrderPreviewResponse)
async def preview_order_signature_for_user(
    payload: KellyOrderPreviewRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    wallet_service: KellyWalletServiceProtocol = Depends(get_wallet_service),
):
    """Build a local signed-order preview for the current user's latest Kelly account."""

    try:
        return await wallet_service.preview_order_signature_for_user(
            int(current_user.id),
            token_id=payload.token_id,
            price=payload.price,
            size=payload.size,
            side=payload.side,
        )
    except Exception as exc:
        raise _translate_wallet_error(exc) from exc
