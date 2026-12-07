import asyncio

from gdo.base.Logger import Logger
from gdo.core.GDO_User import GDO_User
from gdo.core.GDT_String import GDT_String
from gdo.core.GDT_UInt import GDT_UInt
from gdo.mail_accounts.GDO_MailResetBudget import GDO_MailResetBudget
from gdo.mail_accounts.scripts.policy import valid_local
from gdo.mail_accounts.transport import BrokerError, broker
from gdo.mail_accounts.web import MailWebForm, Secret


class provision(MailWebForm):
    def gdo_user_permission(self):
        return 'admin'

    def gdo_create_form(self, form):
        form.add_fields(
            GDT_UInt('owner_id').bytes(8).min(1).label('mail_accounts_owner_id'),
            GDT_String('username').maxlen(64).not_null().label('mail_accounts_username'),
            Secret('gdo_password').maxlen(128).not_null().label('mail_accounts_gdo_password')
            .attr('autocomplete', 'current-password'),
        )
        super().gdo_create_form(form)

    async def form_submitted(self):
        password = self.param_val('gdo_password')
        owner_id = self.param_val('owner_id')
        username = self.param_val('username')
        self.forget()
        actor_id = int(self._env_user.get_id())
        if not self._env_user.is_admin() or not valid_local(username):
            self.err('err_mail_accounts_provision')
            return self.get_form()
        if not GDO_MailResetBudget.take(actor_id):
            self.err('err_mail_accounts_rate')
            return self.get_form()
        if not self.reauthenticated(password):
            self.err('err_mail_accounts_reauth')
            return self.get_form()
        owner = GDO_User.table().get_by_aid(owner_id)
        if (not owner or not owner.is_member() or owner.is_deleted()
                or owner.get_server().get_connector_name().lower() != 'web'):
            self.err('err_mail_accounts_provision')
            return self.get_form()
        try:
            await asyncio.to_thread(broker, 'admin', 'provision', int(owner_id),
                                    actor=actor_id, username=username)
        except BrokerError:
            self.err('err_mail_accounts_provision')
            return self.get_form()
        Logger.message(f'mail_accounts provision actor={actor_id} owner={int(owner_id)}')
        self.clear_form()
        self.msg('msg_mail_accounts_provision')
        return self.get_form()
