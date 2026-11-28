"""Email intake queue: dismissed items leave the queue; priority reflects real deadlines."""
from datetime import datetime, timedelta

from app.db.models.deadline import Deadline, DeadlineSource, DeadlineStatus, DeadlineType
from app.db.models.document import Document, DocumentProcessingStatus
from app.db.models.user import UserRole
from tests.conftest import auth_headers


async def _email_doc(db, org, user, name, *, days_to_deadline=None, deadline_status=DeadlineStatus.SUGGESTED.value):
    doc = Document(
        filename=name,
        s3_url=f"storage://local/org/{org.id}/email/{name}",
        storage_key=f"org/{org.id}/email/{name}",
        uploaded_by_user_id=user.id,
        organization_id=org.id,
        classification="החלטה",
        processing_status=DocumentProcessingStatus.COMPLETED,
        ingestion_method="email_inbound",
        email_subject=f"Fwd: {name}",
        email_from="יוסי מזרחי <yossi@example.com>",
        email_received_at=datetime.utcnow(),
    )
    db.add(doc)
    await db.flush()
    if days_to_deadline is not None:
        db.add(Deadline(
            document_id=doc.id, organization_id=org.id,
            deadline_date=datetime.utcnow() + timedelta(days=days_to_deadline),
            deadline_type=DeadlineType.FILING, description="הגשת כתב הגנה",
            status=deadline_status, source=DeadlineSource.AI.value, confidence_score=0.8,
        ))
        await db.flush()
    return doc


async def test_dismissed_items_leave_the_queue(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    keep = await _email_doc(db_session, firm, lawyer, "decision.pdf")
    drop = await _email_doc(db_session, firm, lawyer, "logo.png")

    resp = await client.post(f"/v1/intake/{drop.id}/dismiss", headers=auth_headers(lawyer))
    assert resp.status_code == 200

    listed = (await client.get("/v1/intake", headers=auth_headers(lawyer))).json()
    ids = [item["id"] for item in (listed.get("items", listed) if isinstance(listed, dict) else listed)]
    assert keep.id in ids and drop.id not in ids

    dismissed = (await client.get("/v1/intake?status=dismissed", headers=auth_headers(lawyer))).json()
    dismissed_ids = [i["id"] for i in (dismissed.get("items", dismissed) if isinstance(dismissed, dict) else dismissed)]
    assert dismissed_ids == [drop.id]


async def test_priority_follows_active_deadlines(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    month_out = await _email_doc(db_session, firm, lawyer, "court-decision.pdf", days_to_deadline=22)
    ignored = await _email_doc(
        db_session, firm, lawyer, "old.pdf", days_to_deadline=-500, deadline_status=DeadlineStatus.DISMISSED.value
    )

    listed = (await client.get("/v1/intake", headers=auth_headers(lawyer))).json()
    items = {i["id"]: i for i in (listed.get("items", listed) if isinstance(listed, dict) else listed)}
    # A filing deadline three weeks away needs attention now, not "low".
    assert items[month_out.id]["priority"] == "medium"
    # A deadline a person dismissed must not make the item "urgent" or "overdue".
    assert items[ignored.id]["priority"] == "low"
    assert "overdue" not in items[ignored.id].get("ai_insight", "")


async def test_dates_already_long_past_on_arrival_are_history_not_overdue(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    # A contract's delivery date from ten months ago is a fact about the past, not an action item.
    contract = await _email_doc(db_session, firm, lawyer, "contract.pdf", days_to_deadline=-300)
    # A court deadline missed by a few days when the decision arrives is still urgent.
    missed = await _email_doc(db_session, firm, lawyer, "late-decision.pdf", days_to_deadline=-3)

    listed = (await client.get("/v1/intake", headers=auth_headers(lawyer))).json()
    items = {i["id"]: i for i in listed["items"]}
    assert items[contract.id]["priority"] == "low"
    assert "overdue" not in items[contract.id]["ai_insight"]
    assert items[contract.id]["nearest_deadline_days"] is None
    assert items[missed.id]["priority"] == "urgent"

    detail = (await client.get(f"/v1/intake/{contract.id}", headers=auth_headers(lawyer))).json()
    assert detail["priority"] == "low"
    assert [d["historical"] for d in detail["ai"]["deadlines"]] == [True]
