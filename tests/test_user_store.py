"""User / Membership / Session 存储：CRUD + 边界 + InMemory 行为。"""

import pytest

from symphony.models.membership import Membership, Role
from symphony.models.session import Session
from symphony.models.user import User, UserStatus
from symphony.store.base import InMemoryStore
from symphony.utils import utc_now


@pytest.fixture()
async def store():
    s = InMemoryStore()
    await s.init()
    return s


async def test_user_crud_and_email_unique(store):
    u = User(email="a@x.com", password_hash="h")
    await store.save_user(u)
    assert (await store.get_user(u.id)).email == "a@x.com"
    assert (await store.get_user_by_email("a@x.com")).id == u.id
    assert len(await store.list_users()) == 1
    # email 重复（不同 id）：与 SQLiteStore 的 unique=True 约束对称，InMemory 亦拒绝
    u2 = User(email="a@x.com", password_hash="h2")
    with pytest.raises(ValueError, match="duplicate email"):
        await store.save_user(u2)
    # 同 id 再存视为 upsert，不视为冲突
    u.password_hash = "h2"
    await store.save_user(u)
    assert (await store.get_user(u.id)).password_hash == "h2"


async def test_user_disabled_status(store):
    u = User(email="b@x.com", password_hash="h", status=UserStatus.DISABLED)
    await store.save_user(u)
    got = await store.get_user(u.id)
    assert got.status == UserStatus.DISABLED


async def test_membership_crud_and_isolation(store):
    u = User(email="m@x.com", password_hash="h")
    await store.save_user(u)
    m = Membership(tenant_id="t1", user_id=u.id, role=Role.OWNER)
    await store.save_membership(m)
    assert (await store.get_membership("t1", u.id)).role == Role.OWNER
    # 租户隔离：另一租户查不到
    assert await store.get_membership("t2", u.id) is None
    assert len(await store.list_memberships("t1")) == 1
    # 用户视角：该 user 加入的租户
    assert len(await store.list_user_memberships(u.id)) == 1
    await store.delete_membership("t1", u.id)
    assert await store.get_membership("t1", u.id) is None


async def test_session_crud_and_user_clear(store):
    u = User(email="s@x.com", password_hash="h")
    await store.save_user(u)
    sess = Session(user_id=u.id, expires_at=utc_now())
    await store.save_session(sess)
    assert (await store.get_session(sess.token)).user_id == u.id
    await store.save_session(Session(user_id=u.id, expires_at=utc_now()))
    await store.delete_user_sessions(u.id)
    assert await store.get_session(sess.token) is None


async def test_session_delete_single(store):
    u = User(email="s2@x.com", password_hash="h")
    await store.save_user(u)
    sess = Session(user_id=u.id, expires_at=utc_now())
    await store.save_session(sess)
    await store.delete_session(sess.token)
    assert await store.get_session(sess.token) is None
