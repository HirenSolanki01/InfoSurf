"""Comprehensive cross-user authorization (IDOR) regression tests."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import ChatMessage, Document
from app.services import rag_service


def _signup_and_login(client: TestClient, email: str, password: str) -> tuple[str, int]:
    """Create a user account, log in, and return (Bearer header, user_id)."""
    signup_res = client.post("/api/auth/signup", json={"email": email, "password": password})
    assert signup_res.status_code == 201
    user_id = signup_res.json()["id"]

    login_res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert login_res.status_code == 200
    token = login_res.json()["access_token"]
    return f"Bearer {token}", user_id


def test_idor_user_b_cannot_access_or_mutate_any_user_a_resource(
    client: TestClient, db_session: Session
) -> None:
    """User B is blocked from listing, reading, uploading, querying, retrying, or deleting A's resources."""
    header_a, user_a_id = _signup_and_login(client, "owner_a@example.com", "StrongPass!Alpha1")
    header_b, _ = _signup_and_login(client, "attacker_b@example.com", "StrongPass!Bravo2")

    ws_a_res = client.post(
        "/api/workspaces",
        headers={"Authorization": header_a},
        json={"name": "Alice Secret Vault"},
    )
    assert ws_a_res.status_code == 201
    ws_a_id = ws_a_res.json()["id"]

    ws_b_res = client.post(
        "/api/workspaces",
        headers={"Authorization": header_b},
        json={"name": "Bob Workspace"},
    )
    assert ws_b_res.status_code == 201
    ws_b_id = ws_b_res.json()["id"]

    # Seed a document, indexed Qdrant vectors, and chat message in Alice's workspace
    doc_a = Document(
        name="Secret_Playbook.pdf",
        source_type="pdf",
        content_text="Top secret vault passcode is TITANIUM-APPLE-9942.",
        status="failed",
        error_code="parse_error",
        workspace_id=ws_a_id,
    )
    db_session.add(doc_a)
    db_session.commit()
    db_session.refresh(doc_a)

    rag_service.add_document_chunks(
        workspace_id=ws_a_id,
        doc_id=doc_a.id,
        doc_name=doc_a.name,
        content=doc_a.content_text or "",
        source_type="pdf",
        user_id=user_a_id,
    )

    msg_a = ChatMessage(
        workspace_id=ws_a_id,
        role="assistant",
        content="The passcode is TITANIUM-APPLE-9942.",
    )
    db_session.add(msg_a)
    db_session.commit()

    # 1. Listing workspaces shows only Bob's own workspaces
    list_b = client.get("/api/workspaces", headers={"Authorization": header_b})
    assert list_b.status_code == 200
    assert [w["id"] for w in list_b.json()] == [ws_b_id]

    # 2. Every workspace/document read & write route against ws_a_id returns 404
    assert (
        client.get(
            f"/api/chat/{ws_a_id}/documents", headers={"Authorization": header_b}
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/chat/{ws_a_id}/documents/{doc_a.id}/content",
            headers={"Authorization": header_b},
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/chat/{ws_a_id}/history", headers={"Authorization": header_b}
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/chat/{ws_a_id}/upload",
            headers={"Authorization": header_b},
            files={"file": ("evil.pdf", b"%PDF-1.4\n%", "application/pdf")},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/chat/{ws_a_id}/add-link",
            headers={"Authorization": header_b},
            json={"source_type": "website", "url": "https://example.com"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/chat/{ws_a_id}/documents/{doc_a.id}/retry",
            headers={"Authorization": header_b},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/chat/{ws_a_id}/query",
            headers={"Authorization": header_b},
            json={"message": "What is the passcode?", "provider": "local"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/chat/{ws_a_id}/query/stream",
            headers={"Authorization": header_b},
            json={"message": "What is the passcode?", "provider": "local"},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/chat/{ws_a_id}/documents/{doc_a.id}",
            headers={"Authorization": header_b},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/workspaces/{ws_a_id}",
            headers={"Authorization": header_b},
        ).status_code
        == 404
    )

    # 3. Cross-workspace doc_id substitution inside Bob's OWN workspace is also rejected
    assert (
        client.get(
            f"/api/chat/{ws_b_id}/documents/{doc_a.id}/content",
            headers={"Authorization": header_b},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/chat/{ws_b_id}/documents/{doc_a.id}/retry",
            headers={"Authorization": header_b},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/chat/{ws_b_id}/documents/{doc_a.id}",
            headers={"Authorization": header_b},
        ).status_code
        == 404
    )

    # 4. Querying Bob's own workspace never retrieves Alice's vector chunks
    bob_query = client.post(
        f"/api/chat/{ws_b_id}/query",
        headers={"Authorization": header_b},
        json={"message": "TITANIUM-APPLE-9942 passcode", "provider": "local"},
    )
    assert bob_query.status_code == 200
    body = bob_query.json()
    assert "TITANIUM-APPLE-9942" not in body["answer"]
    assert body["citations"] == []

    # 5. Alice's workspace & document remain completely intact after Bob's probes
    alice_docs = client.get(
        f"/api/chat/{ws_a_id}/documents", headers={"Authorization": header_a}
    )
    assert alice_docs.status_code == 200
    assert len(alice_docs.json()) == 1
    assert alice_docs.json()[0]["id"] == doc_a.id

