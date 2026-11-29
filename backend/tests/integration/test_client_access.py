"""Who may work with the firm's clients.

Org admins, lawyers and assistants (legal secretaries handle intake and open cases for
clients) may list, add and edit clients; viewers are read-only on cases and documents and
do not get the client list. A client of another firm is never reachable.
"""
from app.db.models.client import Client
from app.db.models.user import UserRole
from tests.conftest import auth_headers


async def test_assistant_can_list_add_and_edit_clients(client, db_session, make_org, make_user):
    firm = await make_org()
    assistant = await make_user(firm, UserRole.ASSISTANT)
    headers = auth_headers(assistant)

    created = await client.post("/v1/clients/", json={"name": "אלון השקעות בע״מ"}, headers=headers)
    assert created.status_code == 201, created.text
    client_id = created.json()["id"]

    listed = await client.get("/v1/clients/", headers=headers)
    assert listed.status_code == 200 and [c["id"] for c in listed.json()] == [client_id]
    assert (await client.get(f"/v1/clients/{client_id}", headers=headers)).status_code == 200

    updated = await client.put(f"/v1/clients/{client_id}", json={"phone_number": "050-1234567"}, headers=headers)
    assert updated.status_code == 200, updated.text
    assert updated.json()["phone_number"] == "050-1234567"


async def test_viewer_gets_no_client_list_and_cannot_add_clients(client, make_org, make_user):
    firm = await make_org()
    viewer = await make_user(firm, UserRole.VIEWER)
    headers = auth_headers(viewer)

    assert (await client.get("/v1/clients/", headers=headers)).status_code == 403
    assert (await client.post("/v1/clients/", json={"name": "Not allowed"}, headers=headers)).status_code == 403


async def test_assistant_cannot_reach_another_firms_client(client, db_session, make_org, make_user):
    mine, theirs = await make_org("Mine"), await make_org("Theirs")
    assistant = await make_user(mine, UserRole.ASSISTANT)
    foreign = Client(name="Their client", organization_id=theirs.id)
    db_session.add(foreign)
    await db_session.flush()

    headers = auth_headers(assistant)
    assert (await client.get(f"/v1/clients/{foreign.id}", headers=headers)).status_code == 403
    assert (await client.put(f"/v1/clients/{foreign.id}", json={"name": "x"}, headers=headers)).status_code == 403
    assert (await client.get("/v1/clients/", headers=headers)).json() == []
