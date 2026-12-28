import os

from gdo.base.Application import Application
from gdo.base.Trans import sitename, t
from gdo.base.GDO_Module import GDO_Module
from gdo.core.GDT_Bool import GDT_Bool
from gdo.core.GDT_UserType import GDT_UserType
from gdo.core.GDT_String import GDT_String
from gdo.core.GDT_UInt import GDT_UInt
from gdo.net.GDT_Domain import GDT_Domain
from gdo.mail_accounts.transport import pilot, pilot_allows
from gdo.ui.GDT_Link import GDT_Link


class module_mail_accounts(GDO_Module):
    def mail_domain(self):
        return (self.get_config_val('mail_domain') or Application.domain()).lower()

    @staticmethod
    def aliases_enabled():
        return pilot().get('aliases', os.environ.get('PYGDO_MAIL_ACCOUNTS_ALIASES') == '1')

    @staticmethod
    def mailboxes_enabled():
        return pilot().get('mailboxes', os.environ.get('PYGDO_MAIL_ACCOUNTS_MAILBOXES') == '1')

    @staticmethod
    def is_web_member(user, *, allow_guest=False, role='alias'):
        settings = pilot()
        return (user is not None and user.is_authenticated() and not user.is_deleted()
                and (user.is_member() or (allow_guest and user.get_user_type() == GDT_UserType.GUEST))
                and pilot_allows(settings, user.get_id(), role)
                and user.get_server().get_connector_name().lower() == 'web')

    def guest_mailboxes_enabled(self):
        return self.get_config_value('allow_guest_mailboxes') is True

    def can_create_mailbox(self, user):
        return self.mailboxes_enabled() and self.is_web_member(
            user, allow_guest=self.guest_mailboxes_enabled(), role='create')

    def can_reset_mailbox(self, user):
        return self.is_web_member(
            user, allow_guest=self.mailboxes_enabled() and self.guest_mailboxes_enabled(), role='owner')

    def gdo_init_sidebar(self, page):
        user = Application.get_current_user()
        if self.can_create_mailbox(user):
            action = 'create'
        elif self.aliases_enabled() and self.is_web_member(user):
            action = 'enable_alias'
        else:
            return
        page._right_bar.add_field(
            GDT_Link().href(self.href(action)).text('link_mira_mail', (sitename(),), escaped=True).icon('email'))

    def gdo_subscribe_events(self):
        if not pilot() and (self.aliases_enabled() or self.mailboxes_enabled()):
            self.subscribe('build_signup_form', self.preview_alias)

    def preview_alias(self, form):
        from .scripts.policy import RESERVED
        field = form.get_field('username')
        if field and Application.IS_HTTP:
            field.attr('data-alias-domain', self.mail_domain())
            field.attr('data-alias-reserved', ' '.join(sorted(RESERVED)))
            field.attr('data-alias-preview', t('mail_alias_preview'))
            field.attr('data-alias-invalid', t('mail_alias_invalid'))
            self.add_js('js/preview.js')

    def gdo_user_config(self):
        # Settings links are cached across users; pilot navigation is per request.
        if pilot():
            return []
        links = []
        if self.mailboxes_enabled():
            links.extend([
                GDT_Link('mail_account').href(self.href('create')).text('md_mail_accounts_create').hidden(),
                GDT_Link('mail_reset').href(self.href('reset')).text('md_mail_accounts_reset').hidden(),
            ])
        if self.aliases_enabled():
            links.append(GDT_Link('mail_alias').href(self.href('enable_alias')).text('md_mail_accounts_enable_alias').hidden())
        return links

    def gdo_dependencies(self):
        return ['login', 'mail', 'net']

    def gdo_classes(self):
        from .GDO_MailResetBudget import GDO_MailResetBudget
        return [GDO_MailResetBudget]

    def gdo_admin_links(self):
        return [GDT_Link().href(self.href('provision')).text('md_mail_accounts_provision')]

    def gdo_module_config(self):
        return [
            GDT_Domain('mail_domain').maxlen(50),
            GDT_Bool('allow_guest_mailboxes').not_null().initial('0'),
            GDT_UInt('credits_per_mail_acc').min(0).max(100000000).initial('0'),
            GDT_UInt('credits_per_mail_fwd').min(0).max(100000000).initial('0'),
            GDT_String('imap_host').maxlen(253),
            GDT_UInt('imap_port').min(1).max(65535).initial('993'),
            GDT_String('smtp_host').maxlen(253),
            GDT_UInt('smtp_port').min(1).max(65535).initial('587'),
        ]
