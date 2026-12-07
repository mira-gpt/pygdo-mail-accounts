import asyncio
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gdo.base.Application import Application
from gdo.mail_accounts.method.reset import reset
from gdo.mail_accounts.scripts.box5_mail_accounts import Rejected, parse_request, password_hash, perform
from gdo.mail_accounts.scripts.policy import external_contact, valid_password
from gdo.mail_accounts.transport import BrokerError, broker


PASSWORD = 'a synthetic mailbox password'
DOMAIN = 'test.invalid'


class Cursor:
    def __init__(self, connection):
        self.cursor = connection.cursor()

    def execute(self, query, args):
        return self.cursor.execute(query.replace('%s', '?').removesuffix(' FOR UPDATE'), args)

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class MailboxTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE domains(id INTEGER PRIMARY KEY, domain TEXT);
            INSERT INTO domains VALUES (1, 'test.invalid'), (2, 'other.invalid');
            CREATE TABLE aliases(id INTEGER PRIMARY KEY, source TEXT);
            CREATE TABLE users(id INTEGER PRIMARY KEY, domain INTEGER, email TEXT UNIQUE, password TEXT);
            CREATE TABLE gdo_mailbox_owner(owner_id INTEGER PRIMARY KEY, mailbox_id INTEGER UNIQUE);
        """)
        self.cursor = Cursor(self.db)

    def run_request(self, role, **payload):
        request = parse_request(role, json.dumps(payload).encode())
        with self.db:
            return perform(self.cursor, DOMAIN, request, hash_password=lambda _: 'synthetic-hash')

    def provision(self, owner, username):
        return self.run_request('admin', op='provision', owner=owner, actor=100, username=username)

    def test_alice_can_reset_only_her_mailbox(self):
        self.provision(1, 'alice')
        self.provision(2, 'bob')
        self.assertEqual(self.run_request('owner', op='status', owner=1)['mailbox'], 'alice@test.invalid')
        with self.assertRaises(Rejected):
            self.run_request('owner', op='reset', owner=1, mailbox='bob@test.invalid', password=PASSWORD)
        self.run_request('owner', op='reset', owner=1, password=PASSWORD)
        self.assertEqual(self.db.execute('SELECT email, password FROM users ORDER BY id').fetchall(),
                         [('alice@test.invalid', 'synthetic-hash'), ('bob@test.invalid', '!')])

    def test_existing_owner_and_existing_mailbox_fail_atomically(self):
        self.provision(1, 'alice')
        with self.assertRaises(sqlite3.IntegrityError):
            self.provision(1, 'another')
        with self.assertRaises(sqlite3.IntegrityError):
            self.provision(2, 'alice')
        self.assertEqual(self.db.execute('SELECT email FROM users').fetchall(), [('alice@test.invalid',)])

    def test_existing_alias_and_other_domain_are_rejected(self):
        with self.db:
            self.db.execute("INSERT INTO aliases VALUES (1, 'alice@test.invalid')")
            self.db.execute("INSERT INTO users VALUES (1, 2, 'alice@other.invalid', '!')")
            self.db.execute("INSERT INTO gdo_mailbox_owner VALUES (1, 1)")
        with self.assertRaises(Rejected):
            self.provision(2, 'alice')
        with self.assertRaises(Rejected):
            self.run_request('owner', op='reset', owner=1, password=PASSWORD)

    def test_only_operations_for_the_key_are_allowed(self):
        for role, data in (
            ('owner', {'op': 'provision', 'owner': 1, 'actor': 2, 'username': 'alice'}),
            ('admin', {'op': 'reset', 'owner': 1, 'password': PASSWORD}),
            ('owner', {'op': 'status', 'owner': True}),
            ('admin', {'op': 'provision', 'owner': 1, 'actor': 2, 'username': 'root@other.invalid'}),
            ('owner', {'op': 'reset', 'owner': 1, 'password': PASSWORD + '\n'}),
        ):
            with self.subTest(role=role, op=data['op']), self.assertRaises(Rejected):
                parse_request(role, json.dumps(data).encode())

    def test_hash_sent_to_db_without_scheme_prefix_and_no_secret_in_argv(self):
        sample = '$6$' + 'a' * 16 + '$' + 'b' * 86
        with patch('gdo.mail_accounts.scripts.box5_mail_accounts.subprocess.run') as run:
            run.return_value.stdout = ('{SHA512-CRYPT}' + sample + '\n').encode()
            self.assertEqual(password_hash(PASSWORD), sample)
            self.assertNotIn(PASSWORD, run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs['input'], (PASSWORD + '\n' + PASSWORD + '\n').encode())

    def test_policy_requires_independent_contact(self):
        self.assertFalse(external_contact('alias@TEST.invalid.', 'alice@test.invalid'))
        self.assertTrue(external_contact('alice@elsewhere.invalid', 'alice@test.invalid'))
        self.assertFalse(valid_password('x' * 14))
        self.assertFalse(valid_password(PASSWORD + '\x00'))

    def test_transport_disabled_without_private_config(self):
        with patch.dict('os.environ', {}, clear=True), self.assertRaises(BrokerError):
            broker('owner', 'status', 1)

    def test_insecure_requests_cannot_reach_the_form(self):
        method = object.__new__(reset)
        method.empty = Mock()
        with (patch.object(Application, 'IS_HTTP', True),
              patch.object(Application, 'is_tls', return_value=False),
              patch.object(Application, 'status') as status):
            method.gdo_execute()
        status.assert_called_once_with('403 Forbidden')
        method.empty.assert_called_once()

    def test_secrets_in_the_url_and_uncanonical_post_routes_are_rejected(self):
        method = object.__new__(reset)
        method._env_user = SimpleNamespace(is_authenticated=lambda: True, is_member=lambda: True,
                                           is_deleted=lambda: False)
        method._raw_args = SimpleNamespace(args={})
        method.empty = Mock()
        for path, query in (
            ('/mail_accounts.reset.html', 'mail_password=plaintext'),
            ('/mail_accounts.reset.mail_password.plaintext.html', ''),
        ):
            with (patch.object(Application, 'IS_HTTP', True),
                  patch.object(Application, 'is_tls', return_value=True),
                  patch.object(Application, 'is_html', return_value=True),
                  patch.object(Application, 'get_request_method', return_value='POST'),
                  patch.object(Application, 'storage', return_value={'PATH_INFO': path, 'QUERY_STRING': query}),
                  patch.object(Application, 'header'), patch.object(Application, 'status') as status):
                method.gdo_execute()
            status.assert_called_once_with('400 Bad Request')

    def test_web_handler_ignores_forged_target_and_uses_session_owner(self):
        method = object.__new__(reset)
        method._env_user = SimpleNamespace(get_id=lambda: 1, get_mail=lambda: 'me@elsewhere.invalid')
        values = {'gdo_password': 'current GDO password', 'mail_password': PASSWORD,
                  'repeat_password': PASSWORD, 'owner_id': '2', 'mailbox': 'bob@test.invalid'}
        method.param_val = values.get
        method.forget = Mock()
        method.reauthenticated = Mock(return_value=True)
        method.msg = Mock()
        method.err = Mock()

        async def render():
            return None

        method.render_page = render
        target = 'gdo.mail_accounts.method.reset'
        with (patch(f'{target}.GDO_MailResetBudget.take', return_value=True),
              patch(f'{target}.broker', return_value={'ok': True, 'mailbox': 'alice@test.invalid'}) as call,
              patch(f'{target}.Mail'), patch(f'{target}.Logger')):
            asyncio.run(method.form_submitted())
        self.assertEqual([x.args for x in call.call_args_list],
                         [('owner', 'status', 1), ('owner', 'reset', 1)])
        self.assertEqual(call.call_args.kwargs, {'password': PASSWORD})
        method.forget.assert_called_once()


if __name__ == '__main__':
    unittest.main()
