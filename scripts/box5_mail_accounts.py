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
    from .policy import valid_local, valid_password
else:
    # Python -I excludes the script directory; restore only this trusted directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from policy import valid_local, valid_password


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
    if request['op'] == 'provision':
        mailbox = f'{request["username"]}@{domain}'
        if len(mailbox) > 100:
            raise Rejected()
        cursor.execute('SELECT id FROM domains WHERE domain=%s FOR UPDATE', (domain,))
        domains = cursor.fetchall()
        if len(domains) != 1:
            raise Rejected()
        cursor.execute('SELECT id FROM aliases WHERE source=%s LIMIT 1', (mailbox,))
        if cursor.fetchone():
            raise Rejected()
        # INSERT only. An existing mailbox or owner must never be taken over or remapped.
        cursor.execute('INSERT INTO users (domain, email, password) VALUES (%s, %s, %s)',
                       (domains[0][0], mailbox, '!'))
        cursor.execute('INSERT INTO gdo_mailbox_owner (owner_id, mailbox_id) VALUES (%s, %s)',
                       (owner, cursor.lastrowid))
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
    parser.add_argument('role', choices=('admin', 'owner'))
    parser.add_argument('--domain', required=True)
    parser.add_argument('--db-user', required=True)
    parser.add_argument('--socket', default='/run/mysqld/mysqld.sock')
    args = parser.parse_args()
    if ('SSH_ORIGINAL_COMMAND' in os.environ
            or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]{0,48}[a-z0-9])?', args.domain)):
        return 2
    signal.alarm(12)
    try:
        request = parse_request(args.role, sys.stdin.buffer.readline(4097))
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
        if request['op'] != 'status':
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
