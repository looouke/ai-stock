from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.services.account_service import account_service
from app.models.schemas import RegistrationRequest

router = APIRouter()
COOKIE_NAME = "stock_session"


class Credentials(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=6, max_length=128)


def current_user(stock_session: str | None = Cookie(default=None)) -> dict:
    return account_service.current_user(stock_session)


def write_session(response: Response, token: str) -> None:
    from app.core.config import settings
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30, secure=settings.session_cookie_secure)


@router.post("/register")
async def register(payload: RegistrationRequest, request: Request, response: Response) -> dict:
    try:
        source_ip = request.client.host if request.client else ""
        user, token = account_service.register(payload.email, payload.password, payload.referral_code, source_ip)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    write_session(response, token)
    return {"user": user, "quota": account_service.quota(user)}


@router.post("/login")
async def login(payload: Credentials, response: Response) -> dict:
    try:
        user, token = account_service.login(payload.email, payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    write_session(response, token)
    return {"user": user, "quota": account_service.quota(user)}


@router.post("/logout")
async def logout(response: Response, stock_session: str | None = Cookie(default=None)) -> dict:
    account_service.logout(stock_session)
    response.delete_cookie(COOKIE_NAME)
    return {"status": "ok"}


@router.get("/me")
async def me(user: dict = Depends(current_user)) -> dict:
    return {"user": user, "quota": account_service.quota(user)}
