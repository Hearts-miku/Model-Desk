"""One-time local setup using Xinference's supported setup and admin APIs.

Run only after configs/private has an owner-only Windows ACL.
Credentials are never printed or returned by Model Desk's HTTP API.
"""
from pathlib import Path
import secrets
import sqlite3
from core import read_json, atomic_json
import adapters

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = 'http://127.0.0.1:9997'
PRIVATE = ROOT/'configs/private'


def main():
    assert PRIVATE.is_dir(), 'Create the private credential directory and its ACL first'
    login_path = PRIVATE/'xinference-login.json'
    access_path = PRIVATE/'xinference-access.json'
    status = adapters.request(ENDPOINT,'/v1/admin/setup/status')
    if status['needs_setup']:
        login = read_json(login_path, {'username':'admin', 'password':secrets.token_urlsafe(30)})
        atomic_json(login_path,login)
        database = ROOT/'xinference/auth/auth.db'
        with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as db:
            token = db.execute("SELECT value FROM system_config WHERE key='setup_token'").fetchone()[0]
        adapters.request(ENDPOINT,'/v1/admin/setup','POST',{**login,'setup_token':token})
    login = read_json(login_path,{})
    if not login: raise RuntimeError('Existing admin account requires its own login; no account was overwritten')
    session = adapters.request(ENDPOINT,'/token','POST',login)
    bearer = session['access_token']
    if not access_path.exists():
        users = adapters.request(ENDPOINT,'/v1/admin/users',api_key=bearer)
        service = next((u for u in users if u['username']=='modeldesk-service'),None)
        if service is None:
            service = adapters.request(ENDPOINT,'/v1/admin/users','POST',{
                'username':'modeldesk-service','password':secrets.token_urlsafe(40),
                'permissions':['models:list','models:read','models:write']}, api_key=bearer)
        key = adapters.request(ENDPOINT,'/v1/admin/keys','POST',{
            'owner':service['id'], 'name':'Model Desk local manager',
            'description':'Local model listing, loading and unloading'},api_key=bearer)
        atomic_json(access_path,{'endpoint':ENDPOINT,'api_key':key['key'],'key_id':key['id']})
    access = read_json(access_path,{})
    result = adapters.probe('xinference',ENDPOINT,api_key=access['api_key'])
    assert result['models']==[], 'Unexpected loaded model during empty installation'
    try:
        adapters.request(ENDPOINT,'/v1/admin/users',api_key=access['api_key'])
    except RuntimeError as exc:
        assert 'HTTP 403' in str(exc), str(exc)
    else:
        raise AssertionError('Service key unexpectedly has user-management access')
    # Revoke the temporary interactive login session; the manager uses its own key.
    if session.get('refresh_token'):
        adapters.request(ENDPOINT,'/v1/auth/logout','POST',{'refresh_token':session['refresh_token']},api_key=bearer)
    print('Admin setup complete; scoped manager key verified; model list empty.')


if __name__=='__main__': main()
