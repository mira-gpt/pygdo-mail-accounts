#!/usr/bin/env python3
"""One bounded JSON request per SSH forced-command invocation; no shell API."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import syslog

if __package__:
    from .policy import alias_error, valid_target, valid_local, valid_password
else:
    # Python -I excludes the script directory; restore only this trusted directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from policy import alias_error, valid_target, valid_local, valid_password


class Rejected(Exception):
    pass


def positive_id(value):
    return type(value) is int and 0 < value < 2**63


def parse_request(role, raw):
    if not raw or len(raw) > 4096:
        raise Rejected()
    request = json.loads(raw)
    if not isinstance(request, dict) or not positive_id(request.get('owner')):
        raise Rejected()
    op = request.get('op')
    if role == 'create' and op == 'create' and set(request) == {'op', 'owner', 'domain', 'username', 'password'}:
        if not alias_error(request['username'], request['domain']) and valid_password(request['password']):
            return request
        raise Rejected()
    if role == 'alias' and op == 'enable' and set(request) == {'op', 'owner', 'domain', 'username', 'target'}:
        if not alias_error(request['username'], request['domain']) and valid_target(request['target'], request['domain']):
            return request
        raise Rejected()
    if role == 'admin' and op == 'provision' and set(request) == {'op', 'owner', 'actor', 'username'}:
        if positive_id(request['actor']) and valid_local(request['username']):
            return request
    elif role == 'owner':
        if op == 'status' and set(request) == {'op', 'owner'}:
            return request
        if op == 'reset' and set(request) == {'op', 'owner', 'password'} and valid_password(request['password']):
            return request
    raise Rejected()


def password_hash(password):
    # Never use doveadm -p: command arguments can be read by other processes.
    result = subprocess.run(
        ['/usr/bin/doveadm', '-O', 'pw', '-s', 'SHA512-CRYPT'],
        input=(password + '\n' + password + '\n').encode(), stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, check=True, timeout=5,
    )
    match = re.fullmatch(rb'\{SHA512-CRYPT\}(\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86})\n?',
                         result.stdout)
    if not match:
        raise Rejected()
    # The legacy password column fits the 106-byte hash but not the scheme prefix.
    # An unprefixed $6$ value requires the SQL passdb default SHA512-CRYPT.
    return match[1].decode('ascii')


def perform(cursor, domain, request, hash_password=password_hash):
    owner = request['owner']
    if request['op'] in ('provision', 'enable', 'create'):
        forwarding = request['op'] == 'enable'
        creating = request['op'] == 'create'
        if (forwarding or creating) and request['domain'] != domain:
            raise Rejected()
        mailbox = f'{request["username"]}@{domain}'
        if len(mailbox) > 100:
            raise Rejected()
        cursor.execute('SELECT id FROM domains WHERE domain=%s FOR UPDATE', (domain,))
        domains = cursor.fetchall()
        if len(domains) != 1:
            raise Rejected()
        if forwarding or creating:
            cursor.execute('SELECT source FROM gdo_alias_owner WHERE owner_id=%s' if forwarding else
                           'SELECT mailbox_id FROM gdo_mailbox_owner WHERE owner_id=%s', (owner,))
            if cursor.fetchone():
                return {'ok': False, 'error': 'linked'}
            cursor.execute('SELECT id FROM users WHERE LOWER(email)=%s LIMIT 1', (mailbox,))
            if cursor.fetchone():
                return {'ok': False, 'error': 'taken'}
        cursor.execute('SELECT id FROM aliases WHERE LOWER(source)=%s LIMIT 1', (mailbox,))
        if cursor.fetchone():
            if forwarding or creating:
                return {'ok': False, 'error': 'taken'}
            raise Rejected()
        if forwarding:
            cursor.execute('INSERT INTO aliases (domain, source, destination) VALUES (%s, %s, %s)',
                           (domains[0][0], mailbox, request['target']))
            cursor.execute('INSERT INTO gdo_alias_owner (owner_id, source) VALUES (%s, %s)', (owner, mailbox))
            return {'ok': True, 'alias': mailbox}
        # INSERT only. An existing mailbox or owner must never be taken over or remapped.
        cursor.execute('INSERT INTO users (domain, email, password) VALUES (%s, %s, %s)',
                       (domains[0][0], mailbox, hash_password(request['password']) if creating else '!'))
        cursor.execute('INSERT INTO gdo_mailbox_owner (owner_id, mailbox_id) VALUES (%s, %s)',
                       (owner, cursor.lastrowid))
        if creating:
            cursor.execute('INSERT INTO aliases (domain, source, destination) VALUES (%s, %s, %s)',
                           (domains[0][0], mailbox, mailbox))
            return {'ok': True, 'mailbox': mailbox}
        return {'ok': True}

    where = 'WHERE link.owner_id=%s AND d.domain=%s'
    if request['op'] == 'reset':
        where += ' FOR UPDATE'
    cursor.execute(
        'SELECT u.id, u.email FROM gdo_mailbox_owner AS link JOIN users AS u ON u.id=link.mailbox_id '
        'JOIN domains AS d ON d.id=u.domain ' + where,
        (owner, domain),
    )
    row = cursor.fetchone()
    if not row or not row[1].endswith('@' + domain):
        raise Rejected()
    mailbox_id, mailbox = row
    if request['op'] == 'reset':
        cursor.execute('UPDATE users SET password=%s WHERE id=%s',
                       (hash_password(request['password']), mailbox_id))
        if cursor.rowcount != 1:
            raise Rejected()
    return {'ok': True, 'mailbox': mailbox}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=('admin', 'owner', 'alias', 'create'))
    parser.add_argument('--domain', required=True)
    parser.add_argument('--db-user', required=True)
    parser.add_argument('--pilot', action='append', help='Restrict to an owner_id:username pair; repeatable')
    parser.add_argument('--socket', default='/run/mysqld/mysqld.sock')
    args = parser.parse_args()
    if ('SSH_ORIGINAL_COMMAND' in os.environ
            or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]{0,48}[a-z0-9])?', args.domain)):
        return 2
    signal.alarm(12)
    try:
        request = parse_request(args.role, sys.stdin.buffer.readline(4097))
        if args.pilot:
            names = dict(pair.split(':', 1) for pair in args.pilot)
            name = names.get(str(request['owner']))
            if not name or request.get('username', name) != name:
                raise Rejected()
        import pymysql
        with pymysql.connect(unix_socket=args.socket, user=args.db_user, database='postfix',
                             connect_timeout=3, read_timeout=4, write_timeout=4) as connection:
            try:
                with connection.cursor() as cursor:
                    response = perform(cursor, args.domain, request)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        if response['ok'] and request['op'] != 'status':
            syslog.syslog(syslog.LOG_NOTICE,
                          f'mail_accounts {request["op"]} actor={request.get("actor", request["owner"])} '
                          f'owner={request["owner"]}')
        print(json.dumps(response))
        return 0
    except Exception:
        # No request echo, SQL diagnostics, passwords, or hashes in the response/log.
        print('{"ok":false}')
        return 1
    finally:
        signal.alarm(0)


if __name__ == '__main__':
    sys.exit(main())
