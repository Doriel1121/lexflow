"""
Alert Engine — checks upcoming/overdue deadlines and creates notifications.

Can be called periodically (cron / background task) or triggered after
a deadline is created/updated.
"""

import logging
from datetime import timedelta
from typing import List, Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.deadline import Deadline
from app.db.models.notification import Notification
from app.db.models.case import Case
from app.db.models.user import User, UserRole
from app.core.config import settings
from app.db.session import AsyncSessionLocal

logger = logging.getLogger(__name__)

# Alert windows (days before the deadline). Each deadline escalates through them once:
# 7 → 3 → 1 → overdue (-1). A deadline created 2 days out gets the 3-day alert, then 1, then overdue.
DEFAULT_ALERT_WINDOWS = [7, 3, 1]
OVERDUE_WINDOW = -1


def _current_window(days_until: float) -> Optional[int]:
    if days_until < 0:
        return OVERDUE_WINDOW
    for window in sorted(DEFAULT_ALERT_WINDOWS):
        if days_until <= window:
            return window
    return None


class AlertEngine:

    async def check_deadlines(
        self,
        db: AsyncSession,
        organization_id: Optional[int] = None,
    ) -> int:
        """Create (and email) alerts for confirmed deadlines entering a new, closer window.
        Returns the number of in-app notifications created."""
        from app.core.timeutil import as_utc, israel_date, utcnow
        from app.db.models.deadline import DeadlineStatus

        now = utcnow()
        cutoff = now + timedelta(days=max(DEFAULT_ALERT_WINDOWS))

        filters = [
            Deadline.is_completed.is_(False),
            Deadline.deadline_date <= cutoff,
            # Only human-confirmed deadlines alert; AI suggestions wait for review.
            Deadline.status == DeadlineStatus.CONFIRMED.value,
            or_(Deadline.alert_window_days.is_(None), Deadline.alert_window_days > OVERDUE_WINDOW),
        ]
        if organization_id:
            filters.append(Deadline.organization_id == organization_id)

        result = await db.execute(select(Deadline).where(and_(*filters)).order_by(Deadline.deadline_date.asc()))
        deadlines = list(result.scalars().all())

        notifications_created = 0
        emails: list[tuple[str, str, str]] = []

        for deadline in deadlines:
            try:
                days_until = (as_utc(deadline.deadline_date) - now).total_seconds() / 86400.0
                window = _current_window(days_until)
                if window is None:
                    continue
                if deadline.alert_window_days is not None and window >= deadline.alert_window_days:
                    continue  # this (or a closer) window was already alerted

                label = deadline.title or deadline.description or "Deadline"
                due = israel_date(deadline.deadline_date).strftime("%d/%m/%Y")
                if window == OVERDUE_WINDOW:
                    alert_type = "deadline_overdue"
                    title = f"⚠️ באיחור / Overdue: {label}"
                    message = f"המועד חלף ב-{due} / Was due on {due}."
                else:
                    alert_type = "deadline_approaching"
                    days_text = f"{max(1, int(days_until))}" if days_until >= 1 else "<1"
                    title = f"⏰ מועד מתקרב / Approaching: {label}"
                    message = f"המועד: {due} (בעוד {days_text} ימים) / Due {due} (in {days_text} day(s))."

                recipients = await self._get_recipients(db, deadline)
                for user_id in recipients:
                    db.add(
                        Notification(
                            user_id=user_id,
                            organization_id=deadline.organization_id,
                            type=alert_type,
                            title=title,
                            message=message,
                            link=f"/cases/{deadline.case_id}" if deadline.case_id else None,
                            source_type="deadline",
                            source_id=deadline.id,
                        )
                    )
                    notifications_created += 1

                if recipients:
                    users = await db.execute(select(User.email).where(User.id.in_(recipients), User.is_active.is_(True)))
                    for (email,) in users.all():
                        emails.append((email, title, message))

                deadline.alert_window_days = window
                deadline.alert_sent_at = now.replace(tzinfo=None)
            except Exception as exc:
                logger.warning("Failed to process alert for deadline %d: %s", deadline.id, type(exc).__name__)
                continue

        await db.commit()

        if emails:
            from app.services import mailer

            for email, title, message in emails:
                link = f"{settings.FRONTEND_URL}/"
                await mailer.send_email(to=email, subject=f"LexFlow — {title}", text=f"{message}\n\n{link}")
        logger.info("Alert engine created %d notifications (%d emails).", notifications_created, len(emails))
        return notifications_created

    async def check_all_organizations(self) -> int:
        """Run alert check across all organizations. Designed for background scheduling."""
        async with AsyncSessionLocal() as db:
            return await self.check_deadlines(db)

    async def _get_recipients(self, db: AsyncSession, deadline: Deadline) -> List[int]:
        """Determine who should receive a deadline notification."""
        recipients = set()

        # 1. The assigned user on the deadline (if any)
        if deadline.assignee_id:
            recipients.add(deadline.assignee_id)

        # 2. The assigned lawyer on the case (if any)
        if deadline.case_id:
            case = await db.get(Case, deadline.case_id)
            if case and case.assigned_lawyer_id:
                recipients.add(case.assigned_lawyer_id)

        # 3. Org admins for this organization
        if deadline.organization_id:
            result = await db.execute(
                select(User.id).where(
                    User.organization_id == deadline.organization_id,
                    User.role == UserRole.ORG_ADMIN,
                    User.is_active == True,
                )
            )
            for row in result.all():
                recipients.add(row[0])

        return list(recipients)


alert_engine = AlertEngine()
