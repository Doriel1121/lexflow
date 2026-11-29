"""Global search (/v1/search): cases, documents and clients in one call.

The e2e run found that searching a case by its title returned 500 while the same search on
the cases page worked: the response serialised the full case (notes, documents, deadlines)
that the search query never loads.
"""
from app.db.models.case import Case, CaseNote
from app.db.models.client import Client
from app.db.models.user import UserRole
from tests.conftest import auth_headers


async def test_searching_a_case_by_title_returns_the_case(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    customer = Client(name="אלון השקעות", organization_id=firm.id)
    db_session.add(customer)
    await db_session.flush()
    case = Case(title="NEEDLE-CASE ערעור", created_by_user_id=lawyer.id, organization_id=firm.id, client_id=customer.id)
    db_session.add(case)
    await db_session.flush()
    db_session.add(CaseNote(case_id=case.id, user_id=lawyer.id, organization_id=firm.id, content="הכנה לדיון"))
    await db_session.flush()
    db_session.expunge_all()  # load the case fresh, as a real request would

    resp = await client.get("/v1/search/", params={"query": "NEEDLE-CASE"}, headers=auth_headers(lawyer))

    assert resp.status_code == 200, resp.text
    [found] = resp.json()["cases"]
    assert found["id"] == case.id
    assert found["title"] == "NEEDLE-CASE ערעור"
    assert found["client_name"] == "אלון השקעות"
    assert found["notes_count"] == 1


async def test_search_never_shows_another_firms_cases_or_clients(client, db_session, make_org, make_user):
    mine, theirs = await make_org("Mine"), await make_org("Theirs")
    me = await make_user(mine, UserRole.LAWYER)
    other = await make_user(theirs, UserRole.LAWYER)
    db_session.add(Case(title="NEEDLE-SECRET", created_by_user_id=other.id, organization_id=theirs.id))
    db_session.add(Client(name="NEEDLE-SECRET client", organization_id=theirs.id))
    await db_session.flush()

    resp = await client.get("/v1/search/", params={"query": "NEEDLE-SECRET"}, headers=auth_headers(me))

    assert resp.status_code == 200, resp.text
    assert resp.json()["cases"] == [] and resp.json()["clients"] == []
