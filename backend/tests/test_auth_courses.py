from tests.conftest import create_course, register


async def test_register_login_me(client):
    h = await register(client, "alice@uni.example")
    r = await client.get("/api/auth/me", headers=h)
    assert r.status_code == 200 and r.json()["email"] == "alice@uni.example"

    r = await client.post("/api/auth/login", json={"email": "ALICE@uni.example", "password": "S3cure-passw0rd"})
    assert r.status_code == 200
    assert "lf_session" in r.cookies  # httpOnly session cookie
    r = await client.post("/api/auth/login", json={"email": "alice@uni.example", "password": "wrong-passw0rd"})
    assert r.status_code == 401
    r = await client.post("/api/auth/register", json={"email": "alice@uni.example", "password": "S3cure-passw0rd"})
    assert r.status_code == 409


async def test_weak_password_rejected(client):
    r = await client.post("/api/auth/register", json={"email": "weak@uni.example", "password": "abcdefghijkl"})
    assert r.status_code == 422


async def test_password_is_hashed(client):
    from sqlalchemy import select

    from app.db.session import session_scope
    from app.models import User

    await register(client, "hash@uni.example")
    async with session_scope() as db:
        u = await db.scalar(select(User).where(User.email == "hash@uni.example"))
        assert u.password_hash.startswith("$argon2id$") and "S3cure" not in u.password_hash


async def test_cookie_session_requires_csrf_header(client):
    await client.post("/api/auth/register", json={"email": "csrf@uni.example", "password": "S3cure-passw0rd"})
    # cookie is set on the client; unsafe request without the custom header must be refused
    r = await client.post("/api/courses", json={"title": "X"})
    assert r.status_code == 403
    r = await client.post("/api/courses", json={"title": "X"}, headers={"X-Requested-With": "lectureforge"})
    assert r.status_code == 201
    client.cookies.clear()


async def test_course_crud_and_ownership(client):
    a = await register(client)
    b = await register(client)
    course = await create_course(client, a)
    assert course["lecture_count"] == 0

    r = await client.get("/api/courses", headers=a)
    assert [c["id"] for c in r.json()] == [course["id"]]
    # another professor sees nothing and cannot touch it
    assert (await client.get("/api/courses", headers=b)).json() == []
    assert (await client.get(f"/api/courses/{course['id']}", headers=b)).status_code == 404
    assert (await client.patch(f"/api/courses/{course['id']}", json={"title": "Hacked"}, headers=b)).status_code == 404
    assert (await client.delete(f"/api/courses/{course['id']}", headers=b)).status_code == 404

    r = await client.patch(f"/api/courses/{course['id']}", json={"title": "ML II", "language": "de"}, headers=a)
    assert r.json()["title"] == "ML II" and r.json()["language"] == "de"
    assert (await client.delete(f"/api/courses/{course['id']}", headers=a)).status_code == 204
    assert (await client.get(f"/api/courses/{course['id']}", headers=a)).status_code == 404


async def test_unauthenticated(client):
    assert (await client.get("/api/courses")).status_code == 401
    assert (await client.get("/api/courses", headers={"Authorization": "Bearer nonsense"})).status_code == 401
