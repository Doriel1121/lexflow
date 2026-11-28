from app.services.audit import compute_audit_hash, log_audit, verify_audit_chain


async def test_log_audit_builds_a_verifiable_hash_chain(db_session, make_org, make_user):
    org = await make_org()
    user = await make_user(org)

    first = await log_audit(
        db_session,
        event_type="test_action",
        organization_id=org.id,
        user_id=user.id,
        metadata_json={"foo": "bar"},
        ip_address="127.0.0.1",
        user_agent="pytest",
    )
    second = await log_audit(db_session, event_type="second_action", organization_id=org.id, user_id=user.id)

    assert first.previous_hash == "GENESIS"
    assert second.previous_hash == first.hash
    assert first.hash == compute_audit_hash(
        organization_id=org.id,
        user_id=user.id,
        event_type="test_action",
        resource_type=None,
        resource_id=None,
        http_method=None,
        path=None,
        status_code=None,
        timestamp_iso=first.timestamp.isoformat(),
        previous_hash="GENESIS",
    )
    assert await verify_audit_chain(db_session, org.id) is True


async def test_audit_chain_detects_tampering(db_session, make_org, make_user):
    org = await make_org()
    user = await make_user(org)
    entry = await log_audit(db_session, event_type="original", organization_id=org.id, user_id=user.id)
    entry.event_type = "tampered"
    await db_session.flush()
    assert await verify_audit_chain(db_session, org.id) is False
