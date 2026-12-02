"""Audit logging helper service."""

import uuid
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog


def record_audit_event(
    db: Session,
    *,
    actor_user_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID,
    details: dict | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """Append an immutable audit log entry to the current DB transaction."""
    entry = AuditLog(
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details or {},
        ip_address=ip_address[:64] if ip_address else None,
    )
    db.add(entry)
    return entry


def list_entity_audit_logs(
    db: Session,
    *,
    entity_type: str,
    entity_id: uuid.UUID,
) -> list[AuditLog]:
    """Fetch chronological audit history for a target entity."""
    return list(
        db.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == entity_type,
                AuditLog.entity_id == entity_id,
            )
            .order_by(AuditLog.created_at.desc())
        ).all()
    )
