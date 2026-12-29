"""Password changes need the current password and end the user's other sessions."""
import asyncio
from uuid import uuid4

import pytest
from flask import g

from asgi import LazyASGIApp
from sharewarez.models import User

OLD = 'oldpassword123'
NEW = 'newpassword456'


@pytest.fixture(params=['user', 'admin'])
def user(request, db_session):
    uid = str(uuid4())
    user = User(name=f'pw_{uid[:8]}', email=f'pw_{uid[:8]}@example.com',
                role=request.param, user_id=uid, is_email_verified=True)
    user.set_password(OLD)
    db_session.add(user)
    db_session.commit()
    return user


def log_in(app, user):
    """A browser with both the session and the remember-me cookie of a login."""
    client = app.test_client()
    with app.test_request_context():
        from flask_login import encode_cookie
        remember = encode_cookie(user.get_id())
    with client.session_transaction() as sess:
        sess['_user_id'] = user.get_id()
        sess['_fresh'] = True
    client.set_cookie('remember_token', remember)
    return client


def forget_cached_user():
    """Flask-Login caches the user on g, which requests share here because the
    db_session fixture keeps an app context open. Real requests never do."""
    g.pop('_login_user', None)


def logged_in(client):
    forget_cached_user()
    return client.get('/settings_password').status_code == 200


def change(client, **fields):
    forget_cached_user()
    return client.post('/settings_password', data=fields)


def download_user(app, client):
    """User ID the ASGI download handler sees for this browser."""
    handler = LazyASGIApp()
    handler._flask_app = app
    cookie = f"session={client.get_cookie('session').value}"
    return asyncio.run(handler._get_user_from_session({'headers': [(b'cookie', cookie.encode())]}))


@pytest.mark.parametrize('extra', [{}, {'current_password': ''}, {'current_password': 'wrong'}])
def test_rejected_without_current_password(app, db_session, user, extra):
    client = log_in(app, user)
    change(client, password=NEW, confirm_password=NEW, **extra)
    db_session.refresh(user)
    assert user.check_password(OLD)
    assert logged_in(client)


def test_change_keeps_this_session_and_ends_the_others(app, db_session, user):
    mine, other = log_in(app, user), log_in(app, user)
    remember_only = log_in(app, user)
    remember_only.delete_cookie('session')
    assert logged_in(other)
    assert download_user(app, other) == user.id

    response = change(mine, current_password=OLD, password=NEW, confirm_password=NEW)

    assert response.status_code == 302
    db_session.refresh(user)
    assert user.check_password(NEW)
    assert logged_in(mine)
    assert download_user(app, mine) == user.id
    assert download_user(app, other) is None
    assert not logged_in(other)
    assert not logged_in(remember_only)


def test_admin_api_cannot_change_own_password(app, db_session, user):
    if user.role != 'admin':
        pytest.skip('admin API')
    client = log_in(app, user)
    forget_cached_user()
    response = client.put(f'/admin/api/user/{user.id}', json={'password': NEW})
    assert response.status_code == 403
    db_session.refresh(user)
    assert user.check_password(OLD)
