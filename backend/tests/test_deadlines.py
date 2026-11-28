"""Deadline review workflow: AI/NER deadlines are suggestions until a person confirms them."""
from datetime import datetime, timedelta, timezone

from app.db.models.deadline import Deadline, DeadlineType
from app.db.models.user import UserRole
from tests.conftest import auth_headers


async def _suggested(db, org, when=None, kind=DeadlineType.FILING):
    d = Deadline(
        organization_id=org.id,
        deadline_date=when or datetime.now(timezone.utc) + timedelta(days=5),
        deadline_type=kind,
        description="Statement of defence due",
        confidence_score=0.8,
        status="suggested",
        source="ai",
    )
    db.add(d)
    await db.flush()
    return d


async def test_manual_deadline_is_confirmed_and_timezone_preserved(client, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    resp = await client.post(
        "/v1/deadlines/",
        # 00:30 Israel time on Jan 10 is still Jan 9 in UTC.
        json={"deadline_date": "2027-01-10T00:30:00+02:00", "deadline_type": "hearing", "title": "Hearing"},
        headers=auth_headers(lawyer),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "confirmed" and body["source"] == "manual"
    stored = datetime.fromisoformat(body["deadline_date"].replace("Z", "+00:00"))
    assert stored == datetime(2027, 1, 9, 22, 30, tzinfo=timezone.utc)


async def test_review_queue_and_summary(client, db_session, make_org, make_user):
    firm, other = await make_org("A"), await make_org("B")
    lawyer = await make_user(firm, UserRole.LAWYER)
    first = await _suggested(db_session, firm)
    second = await _suggested(db_session, firm, kind=DeadlineType.APPEAL)
    await _suggested(db_session, other)  # other firm's suggestion must not leak

    queue = await client.get("/v1/deadlines/?status=suggested", headers=auth_headers(lawyer))
    assert queue.status_code == 200
    assert {d["id"] for d in queue.json()} == {first.id, second.id}

    assert (await client.post(f"/v1/deadlines/{first.id}/confirm", headers=auth_headers(lawyer))).json()["status"] == "confirmed"
    assert (await client.post(f"/v1/deadlines/{second.id}/dismiss", headers=auth_headers(lawyer))).json()["status"] == "dismissed"

    summary = (await client.get("/v1/deadlines/summary", headers=auth_headers(lawyer))).json()
    assert summary == {"suggested": 0, "confirmed": 1, "dismissed": 1}

    # Dismissed suggestions are hidden from the default list.
    default_list = await client.get("/v1/deadlines/", headers=auth_headers(lawyer))
    assert [d["id"] for d in default_list.json()] == [first.id]


async def test_cannot_confirm_other_firms_deadline(client, db_session, make_org, make_user):
    firm_a, firm_b = await make_org("A"), await make_org("B")
    foreign = await _suggested(db_session, firm_a)
    lawyer_b = await make_user(firm_b, UserRole.LAWYER)
    resp = await client.post(f"/v1/deadlines/{foreign.id}/confirm", headers=auth_headers(lawyer_b))
    assert resp.status_code == 404


async def test_alerts_only_fire_for_confirmed_deadlines(db_session, make_org):
    from app.services.alert_engine import alert_engine

    firm = await make_org()
    await _suggested(db_session, firm, when=datetime.now(timezone.utc) + timedelta(days=1))
    created = await alert_engine.check_deadlines(db_session, organization_id=firm.id)
    assert created == 0


async def test_alerts_escalate_through_windows_once_each(db_session, make_org, make_user):
    from app.services.alert_engine import alert_engine

    firm = await make_org()
    await make_user(firm, UserRole.ORG_ADMIN)  # recipient
    deadline = Deadline(
        organization_id=firm.id,
        deadline_date=datetime.now(timezone.utc) + timedelta(days=2, hours=12),
        deadline_type=DeadlineType.FILING,
        title="Appeal",
        status="confirmed",
        source="manual",
    )
    db_session.add(deadline)
    await db_session.flush()

    assert await alert_engine.check_deadlines(db_session, organization_id=firm.id) == 1  # 3-day window
    assert deadline.alert_window_days == 3
    assert await alert_engine.check_deadlines(db_session, organization_id=firm.id) == 0  # no repeat

    deadline.deadline_date = datetime.now(timezone.utc) + timedelta(hours=10)
    await db_session.flush()
    assert await alert_engine.check_deadlines(db_session, organization_id=firm.id) == 1  # 1-day window

    deadline.deadline_date = datetime.now(timezone.utc) - timedelta(hours=1)
    await db_session.flush()
    assert await alert_engine.check_deadlines(db_session, organization_id=firm.id) == 1  # overdue
    assert await alert_engine.check_deadlines(db_session, organization_id=firm.id) == 0
