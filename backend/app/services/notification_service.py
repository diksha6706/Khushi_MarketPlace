"""Idempotent in-app notifications and audited email delivery service."""

from datetime import UTC, datetime
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.email import EmailMessage, get_email_provider
from app.models.notification import (
    EmailDeliveryLog,
    EmailDeliveryStatus,
    Notification,
)
from app.models.user import User


def emit_notification_and_email(
    db: Session,
    *,
    user_id: uuid.UUID,
    event_type: str,
    title: str,
    message: str,
    idempotency_key: str,
    settings: Settings,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    action_url: str | None = None,
    send_email: bool = True,
) -> Notification | None:
    """Create persistent Notification and EmailDeliveryLog idempotently without ever blocking core flows."""
    existing = db.scalar(
        select(Notification).where(Notification.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing

    user = db.get(User, user_id)
    if user is None:
        return None

    notif = Notification(
        id=uuid.uuid4(),
        user_id=user.id,
        event_type=event_type,
        title=title[:200],
        message=message,
        entity_type=entity_type,
        entity_id=entity_id,
        action_url=action_url,
        idempotency_key=idempotency_key,
        is_read=False,
    )
    try:
        with db.begin_nested():
            db.add(notif)
            db.flush()
    except IntegrityError:
        return db.scalar(
            select(Notification).where(
                Notification.idempotency_key == idempotency_key
            )
        )

    if send_email:
        email_key = f"email:{idempotency_key}"
        existing_email = db.scalar(
            select(EmailDeliveryLog).where(
                EmailDeliveryLog.idempotency_key == email_key
            )
        )
        if existing_email is None:
            email_provider = get_email_provider(settings)
            res = email_provider.send_email(
                EmailMessage(
                    recipient_email=user.email,
                    subject=f"[KHUSHI] {title[:180]}",
                    body_text=message,
                )
            )
            delivery_status = (
                EmailDeliveryStatus.SENT
                if res.sent
                else (
                    EmailDeliveryStatus.SKIPPED_DISABLED
                    if res.skipped_disabled
                    else EmailDeliveryStatus.FAILED
                )
            )
            log_row = EmailDeliveryLog(
                id=uuid.uuid4(),
                notification_id=notif.id,
                user_id=user.id,
                recipient_email=user.email,
                event_type=event_type,
                subject=f"[KHUSHI] {title[:180]}",
                body_text=message,
                provider=res.provider,
                status=delivery_status,
                attempt_count=1 if res.sent or not res.skipped_disabled else 0,
                idempotency_key=email_key,
                error_message=res.error_message,
                sent_at=res.sent_at,
            )
            try:
                with db.begin_nested():
                    db.add(log_row)
                    db.flush()
            except IntegrityError:
                pass
    return notif


def list_user_notifications(
    db: Session,
    *,
    user_id: uuid.UUID,
    unread_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    filters = [Notification.user_id == user_id]
    if unread_only:
        filters.append(Notification.is_read.is_(False))
    total = int(db.scalar(select(func.count(Notification.id)).where(*filters)) or 0)
    unread_count = int(
        db.scalar(
            select(func.count(Notification.id)).where(
                Notification.user_id == user_id, Notification.is_read.is_(False)
            )
        )
        or 0
    )
    items = list(
        db.scalars(
            select(Notification)
            .where(*filters)
            .order_by(Notification.created_at.desc(), Notification.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return {
        "items": items,
        "unread_count": unread_count,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, math.ceil(total / page_size)),
    }


def mark_notification_read(
    db: Session, *, notification_id: uuid.UUID, user_id: uuid.UUID
) -> Notification:
    notif = db.scalar(
        select(Notification).where(
            Notification.id == notification_id, Notification.user_id == user_id
        )
    )
    if notif is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found."
        )
    if not notif.is_read:
        notif.is_read = True
        notif.read_at = datetime.now(UTC)
        db.commit()
    return notif


def mark_all_notifications_read(db: Session, *, user_id: uuid.UUID) -> int:
    unread = list(
        db.scalars(
            select(Notification).where(
                Notification.user_id == user_id, Notification.is_read.is_(False)
            )
        ).all()
    )
    now = datetime.now(UTC)
    for n in unread:
        n.is_read = True
        n.read_at = now
    if unread:
        db.commit()
    return len(unread)


def notify_supplier_team(
    db: Session,
    *,
    supplier_profile_id: uuid.UUID,
    event_type: str,
    title: str,
    message: str,
    idempotency_key_prefix: str,
    settings: Settings,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    action_url: str | None = None,
) -> None:
    """Emit idempotent notifications to active owners/managers of a supplier organization."""
    from app.models.business import (
        BusinessMembership,
        BusinessMembershipRole,
        MembershipStatus,
    )
    from app.models.supplier import SupplierProfile

    sp = db.get(SupplierProfile, supplier_profile_id)
    if sp is None:
        return
    user_ids = list(
        db.scalars(
            select(BusinessMembership.user_id).where(
                BusinessMembership.business_account_id == sp.business_account_id,
                BusinessMembership.status == MembershipStatus.ACTIVE,
                BusinessMembership.member_role.in_(
                    [BusinessMembershipRole.OWNER, BusinessMembershipRole.MANAGER]
                ),
            )
        ).all()
    )
    for uid in user_ids:
        emit_notification_and_email(
            db,
            user_id=uid,
            event_type=event_type,
            title=title,
            message=message,
            idempotency_key=f"{idempotency_key_prefix}:{uid}",
            settings=settings,
            entity_type=entity_type,
            entity_id=entity_id,
            action_url=action_url,
        )


def retry_failed_email_deliveries(
    db: Session, *, settings: Settings, limit: int = 50
) -> int:
    email_provider = get_email_provider(settings)
    failed = list(
        db.scalars(
            select(EmailDeliveryLog)
            .where(EmailDeliveryLog.status == EmailDeliveryStatus.FAILED)
            .order_by(EmailDeliveryLog.created_at.asc())
            .limit(limit)
        ).all()
    )
    retried = 0
    for row in failed:
        res = email_provider.send_email(
            EmailMessage(
                recipient_email=row.recipient_email,
                subject=row.subject,
                body_text=row.body_text,
            )
        )
        row.attempt_count += 1
        row.provider = res.provider
        if res.sent:
            row.status = EmailDeliveryStatus.SENT
            row.error_message = None
            row.sent_at = res.sent_at
        elif res.skipped_disabled:
            row.status = EmailDeliveryStatus.SKIPPED_DISABLED
            row.error_message = res.error_message
        else:
            row.error_message = res.error_message
        retried += 1
    if retried:
        db.commit()
    return retried
