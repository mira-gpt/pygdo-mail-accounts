import asyncio
from html import escape

from gdo.base.Application import Application
from gdo.base.Logger import Logger
from gdo.base.Trans import t
from gdo.mail.Mail import Mail
from gdo.mail_accounts.GDO_MailResetBudget import GDO_MailResetBudget
from gdo.mail_accounts.scripts.policy import external_contact, valid_password
from gdo.mail_accounts.transport import BrokerError, broker
from gdo.mail_accounts.web import MailWebForm, Secret
from gdo.message.GDT_HTML import GDT_HTML


class SetupInstructions(GDT_HTML):
    def render_form(self):
        return self.render_html()


class PasswordForm(MailWebForm):
    def _render_setup(self, form, mailbox=None):
        mod = self.gdo_module()
        login = mailbox or t('mail_setup_address')
        servers = []
        for protocol, security in (('imap', 'SSL/TLS'), ('smtp', 'STARTTLS')):
            host = mod.get_config_val(f'{protocol}_host')
            port = mod.get_config_val(f'{protocol}_port')
            server = host or t('mail_setup_missing')
            servers.append(f'<li><strong>{escape(t("mail_setup_" + protocol))}</strong>: '
                           f'{escape(server)}, Port {escape(str(port or "—"))}, {security}</li>')
        form.add_field(SetupInstructions().html(
            f'<section><h3>{escape(t("mail_setup_title"))}</h3>'
            f'<p>{escape(t("mail_setup_manual"))}</p>'
            f'<ul>{"".join(servers)}</ul>'
            f'<p><strong>{escape(t("mail_setup_login"))}</strong>: {escape(login)}<br>'
            f'{escape(t("mail_setup_password"))}</p></section>'))

    def gdo_create_form(self, form):
        form.add_fields(
            Secret('gdo_password').maxlen(128).not_null().label('mail_accounts_gdo_password')
            .attr('autocomplete', 'current-password'),
            Secret('mail_password').minlen(15).maxlen(128).not_null().label('mail_accounts_new_password')
            .attr('autocomplete', 'new-password'),
            Secret('repeat_password').minlen(15).maxlen(128).not_null().label('mail_accounts_repeat_password')
            .attr('autocomplete', 'new-password'),
        )
        super().gdo_create_form(form)

    def password_error(self, owner, current, password, repeat):
        if not GDO_MailResetBudget.take(owner):
            return 'err_mail_accounts_rate'
        if not self.reauthenticated(current):
            return 'err_mail_accounts_reauth'
        if not valid_password(password) or password != repeat or password == current:
            return 'err_mail_accounts_password'


class reset(PasswordForm):
    def allowed_account(self, user):
        return self.gdo_module().can_reset_mailbox(user)

    async def render_page(self):
        owner = int(self._env_user.get_id())
        try:
            result = await asyncio.to_thread(broker, 'owner', 'status', owner)
        except BrokerError:
            self.err('err_mail_accounts_not_linked')
            return self.empty()
        form = self.get_form()
        self._render_setup(form, result['mailbox'])
        return form

    async def form_submitted(self):
        user = self._env_user
        owner = int(user.get_id())
        current = self.param_val('gdo_password')
        password = self.param_val('mail_password')
        repeat = self.param_val('repeat_password')
        self.forget()
        if error := self.password_error(owner, current, password, repeat):
            self.err(error)
        else:
            try:
                # The form cannot supply an owner ID or mailbox selector.
                result = await asyncio.to_thread(broker, 'owner', 'status', owner)
                contact = user.get_mail()
                notify = external_contact(contact, result['mailbox'])
                if user.is_member() and not notify:
                    self.err('err_mail_accounts_contact')
                    return self.get_form()
                await asyncio.to_thread(broker, 'owner', 'reset', owner, password=password)
            except BrokerError:
                self.err('err_mail_accounts_unconfirmed')
                return self.get_form()
            Logger.message(f'mail_accounts reset owner={owner}')
            if not notify:
                self.msg('msg_mail_accounts_password')
                return await self.render_page()
            try:
                sender = Application.config('mail.sender')
                queued = bool(sender) and Mail().sender(sender).recipient(contact).subject('Mailbox password changed').body(
                    'Your linked mailbox password was changed. If that was not you, contact support.'
                ).lazy().send(allow_debug=False)
            except Exception:
                queued = False
            if not queued:
                Logger.warning(f'mail_accounts notification not queued owner={owner}')
                self.err('err_mail_accounts_notification')
            self.msg('msg_mail_accounts_password')
        return await self.render_page()
