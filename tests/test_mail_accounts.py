import asyncio
import json
import sqlite3
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gdo.base.Application import Application
from gdo.base.Render import Mode
from gdo.mail_accounts.method.enable_alias import enable_alias
from gdo.mail_accounts.method.create import create
from gdo.mail_accounts.module_mail_accounts import module_mail_accounts
from gdo.net.GDT_Domain import GDT_Domain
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
        Application.mode(Mode.render_html)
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

    def test_mail_setup_instructions(self):
        module = module_mail_accounts()
        module.config_column('imap_host').val('imap.test.invalid')
        module.config_column('smtp_port').val('1587')
        method = object.__new__(create)
        method.gdo_module = lambda: module
        for language in ('de', 'en'):
            path = Path(__file__).parents[1] / 'lang' / f'mail_accounts_{language}.toml'
            labels = tomllib.loads(path.read_text(encoding='utf-8'))
            with self.subTest(language=language), patch('gdo.mail_accounts.method.reset.t', labels.__getitem__):
                form = Mock()
                method._render_setup(form)
                preview = form.add_field.call_args.args[0].render(Mode.render_form)
                self.assertIn(labels['mail_setup_address'], preview)
                self.assertIn(labels['mail_setup_missing'], preview)
                self.assertIn('imap.test.invalid, Port 993, SSL/TLS', preview)
                self.assertIn('Port 1587, STARTTLS', preview)
                result = method.setup_result('a<b@test.invalid').get_fields()[0].render_html()
                self.assertIn('a&lt;b@test.invalid', result)
                self.assertIn(labels['mail_setup_password'], result)

    def run_request(self, role, **payload):
        request = parse_request(role, json.dumps(payload).encode())
        with self.db:
            return perform(self.cursor, DOMAIN, request, hash_password=lambda _: 'synthetic-hash')

    def provision(self, owner, username):
        return self.run_request('admin', op='provision', owner=owner, actor=100, username=username)

    def enable(self, **overrides):
        data = dict(op='enable', owner=1, domain=DOMAIN, username='alice', target='a+b@elsewhere.invalid')
        return self.run_request('alias', **(data | overrides))

    def test_forwarding_never_replaces_an_existing_address(self):
        self.db.executescript("""
            ALTER TABLE aliases ADD COLUMN domain INTEGER;
            ALTER TABLE aliases ADD COLUMN destination TEXT;
            CREATE TABLE gdo_alias_owner(owner_id INTEGER PRIMARY KEY, source TEXT UNIQUE);
        """)
        self.provision(4, 'bob')
        self.assertEqual('taken', self.enable(username='bob')['error'])
        self.assertEqual('alice@test.invalid', self.enable()['alias'])
        self.assertEqual('taken', self.enable(owner=2)['error'])
        self.assertEqual('linked', self.enable(username='renamed')['error'])
        self.assertEqual([(1, 'alice@test.invalid', 'a+b@elsewhere.invalid')],
                         self.db.execute('SELECT domain,source,destination FROM aliases').fetchall())
        with self.assertRaises(Rejected):
            self.provision(5, 'alice')

    def test_alias_denies_wrong_domain_role_or_target(self):
        for fields in (dict(domain='other.invalid'), dict(username='postmaster'), dict(username='bad name'),
                       dict(target='a@TEST.invalid'), dict(target='a@t.invalid,b@t.invalid'),
                       dict(target='a@sub.test.invalid'), dict(target='a@MIRA-GPT.ORG'),
                       dict(target='a@mogwai.mira-gpt.org'), dict(target='a@mira-gpt.org.'),
                       dict(target='|exec@bad.invalid'), dict(op='reset')):
            with self.subTest(fields=fields), self.assertRaises(Rejected):
                self.enable(**fields)
        with self.assertRaises(Rejected):
            self.run_request('owner', op='enable', owner=1, domain=DOMAIN, username='alice', target='a@b.invalid')

    def test_mira_mail_sidebar(self):
        module = module_mail_accounts()
        with (patch.object(Application, 'get_current_user') as current,
              patch.object(module, 'href', side_effect=lambda action: '/' + action),
              patch('gdo.ui.WithIcon.t', return_value=''),
              patch.dict('os.environ', {}, clear=True)):
            user = current.return_value
            user.is_deleted.return_value = False
            user.get_server.return_value.get_connector_name.return_value = 'Web'
            page = Mock()
            add = page._right_bar.add_field
            module.gdo_init_sidebar(page)
            add.assert_not_called()
            with patch.dict('os.environ', PYGDO_MAIL_ACCOUNTS_ALIASES='1'):
                module.gdo_init_sidebar(page)
                self.assertEqual('/enable_alias', add.call_args.args[0].get_href())
                add.reset_mock()
                with patch.dict('os.environ', PYGDO_MAIL_ACCOUNTS_MAILBOXES='1'):
                    user.is_authenticated.return_value = False
                    module.gdo_init_sidebar(page)
                    user.is_authenticated.return_value = True
                    user.is_member.return_value = False
                    module.gdo_init_sidebar(page)
                    add.assert_not_called()
                    user.is_member.return_value = True
                    module.gdo_init_sidebar(page)
                    add.assert_called_once()
                    self.assertEqual('/create', add.call_args.args[0].get_href())

    def test_web_pilot_is_scoped_to_owners(self):
        settings = {'owners': [12], 'mailboxes': True, 'aliases': True}
        user = Mock()
        user.is_deleted.return_value = False
        user.get_server.return_value.get_connector_name.return_value = 'web'
        with (patch.object(Application, 'IS_HTTP', True),
              patch.object(Application, 'domain', return_value=DOMAIN),
              patch('gdo.mail_accounts.transport.site_config', return_value=settings),
              patch('gdo.mail_accounts.transport.subprocess.run') as run):
            user.get_id.return_value = '13'
            self.assertFalse(module_mail_accounts.is_web_member(user))
            with self.assertRaises(BrokerError):
                broker('owner', 'status', 13)
            run.assert_not_called()
            user.get_id.return_value = '12'
            self.assertTrue(module_mail_accounts.is_web_member(user))
            self.assertEqual([], module_mail_accounts().gdo_user_config())

    def test_public_reset_is_separate_from_creation_alias_and_admin(self):
        from gdo.mail_accounts.transport import pilot_allows
        settings = {'owners': [12], 'mailboxes': True, 'public_reset': True}
        self.assertTrue(pilot_allows(settings, 13, 'owner'))
        for role in ('create', 'alias', 'admin'):
            self.assertFalse(pilot_allows(settings, 13, role))
        settings['public_create'] = True
        self.assertTrue(pilot_allows(settings, 13, 'create'))
        self.assertFalse(pilot_allows(settings, 13, 'alias'))
        self.assertFalse(pilot_allows(settings, 13, 'admin'))
        settings['mailboxes'] = False
        self.assertFalse(pilot_allows(settings, 13, 'owner'))

    def test_public_create_sidebar_and_broker_keep_other_roles_private(self):
        settings = {'owners': [12], 'mailboxes': True, 'aliases': True,
                    'public_create': True, 'ssh_config': '/mock/config'}
        module = module_mail_accounts()
        module.config_column('allow_guest_mailboxes').val('1')
        user = Mock()
        user.get_id.return_value = '13'
        user.get_user_type.return_value = 'guest'
        user.get_server.return_value.get_connector_name.return_value = 'Web'
        user.is_deleted.return_value = False
        user.is_authenticated.return_value = True
        with (patch.object(Application, 'IS_HTTP', True),
              patch.object(Application, 'domain', return_value=DOMAIN),
              patch.object(Application, 'get_current_user', return_value=user),
              patch.object(module, 'href', side_effect=lambda action: '/' + action),
              patch('gdo.ui.WithIcon.t', return_value=''),
              patch('gdo.mail_accounts.transport.site_config', return_value=settings),
              patch('gdo.mail_accounts.transport.subprocess.run') as run):
            for member in (True, False):
                user.is_member.return_value = member
                self.assertFalse(module.can_reset_mailbox(user))
                page = Mock()
                module.gdo_init_sidebar(page)
                self.assertEqual('/create', page._right_bar.add_field.call_args.args[0].get_href())
                self.assertFalse(module.is_web_member(user))
            for role, op in (('alias', 'enable'), ('owner', 'reset'), ('admin', 'provision')):
                with self.assertRaises(BrokerError):
                    broker(role, op, 13)
            run.assert_not_called()
            run.return_value.stdout = '{"ok":true,"mailbox":"guest-13@test.invalid"}'
            broker('create', 'create', 13, domain=DOMAIN, username='guest-13', password=PASSWORD)
            run.assert_called_once()
            module.config_column('allow_guest_mailboxes').val('0')
            self.assertFalse(module.can_create_mailbox(user))

    def test_domain_validation(self):
        for value in ('', None, 'Example.org', 'a-b.sub.example.org'):
            self.assertTrue(GDT_Domain('domain').validate(value))
        for value in ('localhost', 'https://test.org', 'a@b.org', 'test.org:25', '1.2.3.4',
                      '-a.org', 'a-.org', 'a..org', 'a.org.', 'a.org\n', 'a' * 64 + '.org'):
            self.assertFalse(GDT_Domain('domain').validate(value), value)

    def test_preview_uses_domain_override_and_fallback(self):
        module = module_mail_accounts()
        field = module.config_column('mail_domain')
        self.assertFalse(field.validate('a' * 49 + '.org'))
        form = Mock()
        with (patch.object(Application, 'domain', return_value='www.test.invalid'),
              patch.object(Application, 'IS_HTTP', True), patch.object(module, 'add_js'),
              patch('gdo.mail_accounts.module_mail_accounts.t', return_value='Label')):
            self.assertEqual('www.test.invalid', module.mail_domain())
            field.val('TEST.invalid')
            module.preview_alias(form)
            form.get_field.return_value.attr.assert_any_call('data-alias-domain', DOMAIN)

    def test_alias_web_identity_and_confirmation(self):
        method = object.__new__(enable_alias)
        method._raw_args = SimpleNamespace(args={'mail_price':['0']})
        module = module_mail_accounts()
        module.config_column('mail_domain').val('TEST.invalid')
        method.gdo_module = Mock(return_value=module)
        user = method._env_user = Mock()
        user.is_deleted.return_value = False
        user.get_server.return_value.get_connector_name.return_value = 'Web'
        user.get_name.return_value = 'Alice'
        user.get_id.return_value = '12'
        method.msg = Mock()
        method.err = Mock()
        with (patch.object(Application, 'domain', return_value='www.test.invalid'),
              patch.object(module_mail_accounts, 'aliases_enabled', return_value=True) as enabled,
              patch('gdo.mail_accounts.activation.broker', return_value={'alias':'alice@test.invalid'}) as call):
            user.is_authenticated.return_value = False
            asyncio.run(method.form_submitted())
            user.is_authenticated.return_value = True
            user.get_mail.return_value = None
            asyncio.run(method.form_submitted())
            user.get_mail.return_value = 'a@elsewhere.invalid'
            user.get_server.return_value.get_connector_name.return_value = 'Telegram'
            asyncio.run(method.form_submitted())
            user.get_server.return_value.get_connector_name.return_value = 'Web'
            user.get_mail.return_value = 'a@mogwai.mira-gpt.org'
            asyncio.run(method.form_submitted())
            method.err.assert_called_with('err_mail_alias_contact')
            user.get_mail.return_value = 'a@elsewhere.invalid'
            enabled.return_value = False
            asyncio.run(method.form_submitted())
            call.assert_not_called()
            enabled.return_value = True
            asyncio.run(method.form_submitted())
            call.assert_called_once_with('alias', 'enable', 12, domain=DOMAIN, username='alice', target='a@elsewhere.invalid')
            method.msg.assert_called_once()

    def test_self_service_mailbox(self):
        self.db.executescript("""
            ALTER TABLE aliases ADD COLUMN domain INTEGER;
            ALTER TABLE aliases ADD COLUMN destination TEXT;
        """)
        data = dict(op='create', owner=1, domain=DOMAIN, username='alice', password=PASSWORD)
        for bad in (dict(domain='other.invalid'), dict(username='postmaster'), dict(password='short'),
                    dict(actor=1)):
            with self.assertRaises(Rejected):
                self.run_request('create', **(data | bad))
        with self.assertRaises(Rejected):
            self.run_request('owner', **data)
        self.assertEqual('alice@test.invalid', self.run_request('create', **data)['mailbox'])
        self.assertEqual('linked', self.run_request('create', **data)['error'])
        self.assertEqual('taken', self.run_request('create', **(data | dict(owner=2)))['error'])
        self.assertEqual([('alice@test.invalid', 'alice@test.invalid')],
                         self.db.execute('SELECT source,destination FROM aliases').fetchall())
        self.assertEqual([('synthetic-hash',)], self.db.execute('SELECT password FROM users').fetchall())
        self.assertEqual('alice@test.invalid', self.run_request('owner', op='status', owner=1)['mailbox'])

    def test_guest_creation_is_opt_in_and_owner_scoped(self):
        module = module_mail_accounts()
        module.config_column('mail_domain').val(DOMAIN)
        method = object.__new__(create)
        method.gdo_module = Mock(return_value=module)
        user = method._env_user = Mock()
        user.get_id.return_value = '12'
        user.is_authenticated.return_value = True
        user.is_deleted.return_value = user.is_member.return_value = False
        user.get_user_type.return_value = 'guest'
        user.get_server.return_value.get_connector_name.return_value = 'Web'
        user.get_name.return_value = '~Alice~'
        user.get_mail.return_value = None
        method._raw_args = SimpleNamespace(args={'mail_price': ['0']})
        method.param_val = dict(gdo_password='web', mail_password=PASSWORD, repeat_password=PASSWORD).get
        method.forget, method.msg, method.err, method.setup_result = Mock(), Mock(), Mock(), Mock()
        method.reauthenticated = Mock(return_value=True)
        with (patch.object(module, 'mailboxes_enabled', return_value=True) as enabled,
              patch('gdo.mail_accounts.module_mail_accounts.pilot', return_value={}) as pilot,
              patch('gdo.mail_accounts.method.reset.GDO_MailResetBudget.take', return_value=True),
              patch('gdo.mail_accounts.activation.broker', return_value={'mailbox': 'guest-12@test.invalid'}) as call):
            self.assertFalse(method.allowed_account(user))
            module.config_column('allow_guest_mailboxes').val('1')
            self.assertTrue(method.allowed_account(user))
            self.assertFalse(module.is_web_member(user))
            self.assertTrue(module.can_reset_mailbox(user))
            pilot.return_value = {'owners': [13]}
            self.assertFalse(module.can_reset_mailbox(user))
            self.assertFalse(method.allowed_account(user))
            pilot.return_value = {}
            enabled.return_value = False
            self.assertFalse(method.allowed_account(user))
            enabled.return_value = True
            user.is_authenticated.return_value = False
            self.assertFalse(method.allowed_account(user))
            user.is_authenticated.return_value = True
            asyncio.run(method.form_submitted())
            call.assert_called_once_with('create', 'create', 12, domain=DOMAIN, username='guest-12', password=PASSWORD)
            method.setup_result.assert_called_once_with('guest-12@test.invalid')
            user.is_member.return_value = True
            user.get_name.return_value = 'Alice'
            asyncio.run(method.form_submitted())
            method.err.assert_called_with('err_mail_alias_contact')
            call.assert_called_once()

    def test_self_service_form_and_debit(self):
        method = object.__new__(create)
        module = module_mail_accounts()
        module.config_column('mail_domain').val(DOMAIN)
        method.gdo_module = Mock(return_value=module)
        self.assertEqual(0, method.price())
        module.config_column('credits_per_mail_acc').val('5')
        module.config_column('credits_per_mail_fwd').val('8')
        self.assertEqual(5, method.price())
        alias = object.__new__(enable_alias)
        alias.gdo_module = method.gdo_module
        self.assertEqual(8, alias.price())
        user = method._env_user = Mock()
        user.is_deleted.return_value = False
        user.get_server.return_value.get_connector_name.return_value = 'Web'
        user.get_name.return_value = 'Alice'
        user.get_mail.return_value = 'alice@elsewhere.invalid'
        user.get_id.return_value = '12'
        values = dict(gdo_password='web', mail_password=PASSWORD, repeat_password='wrong')
        method.param_val = values.get
        method._raw_args = SimpleNamespace(args={'mail_price':['5']})
        method.forget = Mock()
        method.reauthenticated = Mock(return_value=True)
        method.msg, method.err = Mock(), Mock()
        with (patch.object(module_mail_accounts, 'mailboxes_enabled', return_value=True),
              patch('gdo.mail_accounts.method.reset.GDO_MailResetBudget.take', return_value=True),
              patch('gdo.mail_accounts.activation.module_enabled', return_value=True),
              patch('gdo.mail_accounts.activation.IPC.send'),
              patch.object(Application, 'db') as database,
              patch('gdo.mail_accounts.activation.broker') as call):
            db = database.return_value
            db.is_in_transaction.return_value = False
            asyncio.run(method.form_submitted())
            method.err.assert_called_with('err_mail_accounts_password')
            values['repeat_password'] = PASSWORD
            method._raw_args.args['mail_price'] = ['0']
            asyncio.run(method.form_submitted())
            method.err.assert_called_with('err_mail_alias_price')
            db.begin.assert_not_called()
            method._raw_args.args['mail_price'] = ['5']
            db.query.return_value.rowcount = 0
            asyncio.run(method.form_submitted())
            method.err.assert_called_with('err_mail_alias_credits')
            call.assert_not_called()
            db.query.return_value.rowcount = 1
            call.side_effect = BrokerError('taken')
            asyncio.run(method.form_submitted())
            self.assertEqual(2, db.rollback.call_count)
            db.commit.assert_not_called()
            call.side_effect = None
            call.return_value = {'mailbox':'alice@test.invalid'}
            asyncio.run(method.form_submitted())
            call.assert_called_with('create', 'create', 12, domain=DOMAIN, username='alice', password=PASSWORD)
            db.commit.assert_called_once()
            method.msg.assert_called_once()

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
        method.allowed_account = Mock(return_value=True)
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
        method._env_user = SimpleNamespace(get_id=lambda: 1, get_mail=lambda: 'me@elsewhere.invalid',
                                           is_member=lambda: True)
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

    def test_guest_reset_requires_guest_password_but_not_external_contact(self):
        module = module_mail_accounts()
        method = object.__new__(reset)
        method.gdo_module = Mock(return_value=module)
        user = method._env_user = Mock()
        user.get_id.return_value = '12'
        user.get_user_type.return_value = 'guest'
        user.is_authenticated.return_value = True
        user.is_deleted.return_value = user.is_member.return_value = False
        user.get_server.return_value.get_connector_name.return_value = 'Web'
        user.get_mail.return_value = None
        method.param_val = dict(gdo_password='guest login', mail_password=PASSWORD,
                                repeat_password=PASSWORD, owner_id='13').get
        method.forget, method.msg, method.err, method.get_form = Mock(), Mock(), Mock(), Mock()
        method.reauthenticated = Mock(return_value=False)
        target = 'gdo.mail_accounts.method.reset'
        with (patch.object(module, 'mailboxes_enabled', return_value=True),
              patch('gdo.mail_accounts.module_mail_accounts.pilot', return_value={}),
              patch(f'{target}.GDO_MailResetBudget.take', return_value=True),
              patch(f'{target}.broker', return_value={'mailbox': 'guest-12@test.invalid'}) as call,
              patch(f'{target}.Mail') as mail, patch(f'{target}.Logger'),
              patch.object(reset, 'render_page')):
            module.config_column('allow_guest_mailboxes').val('0')
            self.assertFalse(method.allowed_account(user))
            module.config_column('allow_guest_mailboxes').val('1')
            self.assertTrue(method.allowed_account(user))
            asyncio.run(method.form_submitted())
            method.err.assert_called_with('err_mail_accounts_reauth')
            call.assert_not_called()
            method.reauthenticated.return_value = True
            asyncio.run(method.form_submitted())
            call.assert_called_with('owner', 'reset', 12, password=PASSWORD)
            method.msg.assert_called_with('msg_mail_accounts_password')
            mail.assert_not_called()
            user.is_member.return_value = True
            call.reset_mock()
            asyncio.run(method.form_submitted())
            method.err.assert_called_with('err_mail_accounts_contact')
            call.assert_called_once_with('owner', 'status', 12)


if __name__ == '__main__':
    unittest.main()
