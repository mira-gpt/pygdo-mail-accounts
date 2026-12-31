from gdo.mail_accounts.activation import Activation
from gdo.mail_accounts.method.reset import PasswordForm
from gdo.core.GDT_Container import GDT_Container
from gdo.ui.GDT_Link import GDT_Link


class create(Activation, PasswordForm):
    mailbox = True

    def allowed_account(self, user):
        return self.gdo_has_permission(user)

    def gdo_create_form(self, form):
        self._render_setup(form)
        super().gdo_create_form(form)
        mod = self.gdo_module()
        if mod.aliases_enabled() and mod.is_web_member(self._env_user):
            form.actions().add_field(GDT_Link().href(mod.href('enable_alias')).text('md_mail_accounts_enable_alias'))
        if mod.can_reset_mailbox(self._env_user):
            form.actions().add_field(GDT_Link().href(mod.href('reset')).text('md_mail_accounts_reset'))

    def setup_result(self, address):
        result = GDT_Container()
        self._render_setup(result, address)
        return result
