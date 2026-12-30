from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.errors import (
    AccountLinkRequiredError,
    FirebaseAlreadyLinkedError,
    FirebaseTokenInvalidError,
    InvalidRoleSelectionError,
    RoleAlreadyAssignedError,
)
from app.models.user import User, UserRole
from app.services.auth_service import (
    create_access_token,
    get_current_user,
    get_password_hash,
    verify_password,
)
from app.services.firebase_service import FirebaseAuthError, verify_firebase_token

router = APIRouter()


# ── Request / Response schemas ────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    name: str
    email: EmailStr
    password: str
    role: UserRole = UserRole.FARMER


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class FirebaseAuthRequest(BaseModel):
    id_token: str


class SelectRoleRequest(BaseModel):
    role: UserRole


class FirebaseLinkWithPasswordRequest(BaseModel):
    id_token: str
    password: str


class UserResponse(BaseModel):
    id: str
    name: str
    email: str
    role: Optional[str] = None
    needs_role_selection: bool = False
    profile_image: Optional[str] = None
    auth_provider: str = "local"
    email_verified: bool = False
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


def _role_to_str(role: Optional[UserRole | str]) -> Optional[str]:
    if role is None:
        return None
    return role.value if isinstance(role, UserRole) else str(role)


def _build_user_response(user: User) -> UserResponse:
    role_value = _role_to_str(user.role)
    return UserResponse(
        id=str(user.id),
        name=user.name,
        email=str(user.email),
        role=role_value,
        needs_role_selection=role_value is None,
        profile_image=user.profile_image,
        auth_provider=user.auth_provider or "local",
        email_verified=bool(user.email_verified),
        created_at=user.created_at,
    )


def _build_token_response(user: User) -> TokenResponse:
    role_value = _role_to_str(user.role)
    token = create_access_token({"sub": str(user.id), "role": role_value})
    return TokenResponse(
        access_token=token,
        user=_build_user_response(user),
    )


def _decode_firebase_or_raise(id_token: str) -> dict:
    try:
        return verify_firebase_token(id_token)
    except FirebaseAuthError as exc:
        raise FirebaseTokenInvalidError() from exc


def _link_user_to_firebase(user: User, decoded: dict) -> None:
    user.firebase_uid = decoded["uid"]
    if user.password_hash:
        user.auth_provider = "both"
    else:
        user.auth_provider = "firebase"
    if decoded.get("email_verified"):
        user.email_verified = True
    if not user.profile_image and decoded.get("picture"):
        user.profile_image = decoded["picture"]


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(data: RegisterRequest, session: AsyncSession = Depends(get_db)):
    """Register a new user and return JWT token."""
    normalized_email = data.email.strip().lower()
    existing = await session.scalar(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        name=data.name,
        email=normalized_email,
        password_hash=get_password_hash(data.password),
        auth_provider="local",
        email_verified=False,
        role=data.role,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=400, detail="Email already registered") from exc

    return _build_token_response(user)


@router.post("/login", response_model=TokenResponse)
async def login(data: LoginRequest, session: AsyncSession = Depends(get_db)):
    """Authenticate user with email/password and return JWT token."""
    normalized_email = data.email.strip().lower()
    user = await session.scalar(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    if not user or not user.is_active or not verify_password(data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    return _build_token_response(user)


@router.post("/firebase", response_model=TokenResponse)
async def firebase_auth(data: FirebaseAuthRequest, session: AsyncSession = Depends(get_db)):
    """Authenticate or register a user via a verified Firebase ID token."""
    decoded = _decode_firebase_or_raise(data.id_token)
    uid = decoded.get("uid")
    raw_email = decoded.get("email")
    if not uid or not raw_email:
        raise FirebaseTokenInvalidError()

    email = raw_email.strip().lower()
    user = await session.scalar(select(User).where(User.firebase_uid == uid))

    if user:
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is inactive",
            )
        changed = False
        if not user.profile_image and decoded.get("picture"):
            user.profile_image = decoded["picture"]
            changed = True
        if decoded.get("email_verified") and not user.email_verified:
            user.email_verified = True
            changed = True
        if changed:
            await session.commit()
        return _build_token_response(user)

    existing_by_email = await session.scalar(
        select(User).where(func.lower(User.email) == email)
    )
    if existing_by_email:
        raise AccountLinkRequiredError()

    display_name = (decoded.get("name") or "").strip() or email.split("@")[0]
    user = User(
        name=display_name,
        email=email,
        password_hash=None,
        firebase_uid=uid,
        auth_provider="firebase",
        email_verified=bool(decoded.get("email_verified")),
        profile_image=decoded.get("picture"),
        role=None,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise AccountLinkRequiredError() from exc

    return _build_token_response(user)


@router.post("/firebase/link-account", response_model=TokenResponse)
async def link_firebase_with_password(
    data: FirebaseLinkWithPasswordRequest,
    session: AsyncSession = Depends(get_db),
):
    """Link a Firebase account to an existing local account after verifying the local password."""
    decoded = _decode_firebase_or_raise(data.id_token)
    uid = decoded.get("uid")
    raw_email = decoded.get("email")
    if not uid or not raw_email:
        raise FirebaseTokenInvalidError()

    already_linked = await session.scalar(select(User).where(User.firebase_uid == uid))
    if already_linked:
        raise FirebaseAlreadyLinkedError()

    email = raw_email.strip().lower()
    user = await session.scalar(select(User).where(func.lower(User.email) == email))
    if not user or not user.is_active or not verify_password(data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    _link_user_to_firebase(user, decoded)
    await session.commit()
    return _build_token_response(user)


@router.post("/firebase/link", response_model=UserResponse)
async def link_firebase_authenticated(
    data: FirebaseAuthRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Link a Firebase account to the currently authenticated user."""
    decoded = _decode_firebase_or_raise(data.id_token)
    uid = decoded.get("uid")
    if not uid:
        raise FirebaseTokenInvalidError()

    already_linked = await session.scalar(select(User).where(User.firebase_uid == uid))
    if already_linked and already_linked.id != current_user.id:
        raise FirebaseAlreadyLinkedError()

    _link_user_to_firebase(current_user, decoded)
    await session.commit()
    return _build_user_response(current_user)


ALLOWED_SELF_ASSIGN_ROLES = {
    UserRole.FARMER,
    UserRole.SCIENTIST,
    UserRole.AGRICULTURIST,
}


@router.post("/select-role", response_model=TokenResponse)
async def select_role(
    data: SelectRoleRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Assign an initial role once for a user who signed up via Google without a role."""
    if current_user.role is not None:
        raise RoleAlreadyAssignedError()
    if data.role not in ALLOWED_SELF_ASSIGN_ROLES:
        raise InvalidRoleSelectionError()

    current_user.role = data.role
    await session.commit()
    return _build_token_response(current_user)


@router.get("/me", response_model=UserResponse)
async def me(current_user: User = Depends(get_current_user)):
    """Get current authenticated user info."""
    return _build_user_response(current_user)


@router.post("/logout")
async def logout():
    """Logout (JWT is stateless — client should delete the token)."""
    return {"message": "Logged out successfully"}
