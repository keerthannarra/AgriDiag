from datetime import datetime
from typing import List

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.chat_message import ChatMessage
from app.models.user import User
from app.services.auth_service import get_current_user
from app.services.chat_service import check_rate_limit, generate_agricultural_reply

router = APIRouter()


class ChatRequest(BaseModel):
    message: str


class ChatMessageResponse(BaseModel):
    id: str
    role: str
    content: str
    created_at: datetime


class ChatHistoryResponse(BaseModel):
    messages: List[ChatMessageResponse]


class ChatSendResponse(BaseModel):
    user_message: ChatMessageResponse
    assistant_message: ChatMessageResponse


def _to_response(msg: ChatMessage) -> ChatMessageResponse:
    return ChatMessageResponse(
        id=str(msg.id),
        role=msg.role,
        content=msg.content,
        created_at=msg.created_at,
    )


@router.get("/history", response_model=ChatHistoryResponse)
async def get_chat_history(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Return the authenticated user's saved chat history."""
    rows = (
        await session.scalars(
            select(ChatMessage)
            .where(ChatMessage.user_id == current_user.id)
            .order_by(ChatMessage.created_at.asc())
            .limit(50)
        )
    ).all()
    return ChatHistoryResponse(messages=[_to_response(row) for row in rows])


@router.post("/message", response_model=ChatSendResponse)
async def send_chat_message(
    data: ChatRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Send a message to the Gemini-powered agricultural assistant."""
    check_rate_limit(str(current_user.id))

    history = (
        await session.scalars(
            select(ChatMessage)
            .where(ChatMessage.user_id == current_user.id)
            .order_by(ChatMessage.created_at.desc())
            .limit(10)
        )
    ).all()
    history_chrono = list(reversed(history))

    reply_text = await generate_agricultural_reply(
        user_message=data.message,
        user_role=current_user.role,
        history=history_chrono,
        session=session,
    )

    user_msg = ChatMessage(
        user_id=current_user.id,
        role="user",
        content=data.message.strip(),
    )
    assistant_msg = ChatMessage(
        user_id=current_user.id,
        role="assistant",
        content=reply_text,
    )
    session.add(user_msg)
    session.add(assistant_msg)
    await session.commit()

    return ChatSendResponse(
        user_message=_to_response(user_msg),
        assistant_message=_to_response(assistant_msg),
    )


@router.delete("/history")
async def clear_chat_history(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Clear the authenticated user's saved chat history."""
    await session.execute(
        delete(ChatMessage).where(ChatMessage.user_id == current_user.id)
    )
    await session.commit()
    return {"message": "Chat history cleared"}
