import asyncio
from contextlib import contextmanager

from gdo.base.Application import Application
from gdo.base.IPC import IPC
from gdo.base.Util import module_enabled
from gdo.form.GDT_Hidden import GDT_Hidden
from gdo.mail_accounts.scripts.policy import alias_error, valid_target
from gdo.mail_accounts.transport import BrokerError, broker


@contextmanager
def charge(user, price):
    if price == 0:
        yield
        return
    if not module_enabled('payment_credits') or not 0 < price <= 100000000:
        raise BrokerError('unavailable')
    db = Application.db()
    if db.is_in_transaction():
        raise BrokerError('unavailable')
    uid = int(user.get_id())
    db.begin()
    try:
        result = db.query(
            f"UPDATE gdo_usersetting SET uset_val = CAST(uset_val AS DECIMAL(30,0)) - {price} "
            f"WHERE uset_user = {uid} AND uset_key = 'credits' "
            f"AND CAST(uset_val AS DECIMAL(30,0)) >= {price}")
        if result.rowcount != 1:
            raise BrokerError('credits')
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise
    user._vals.pop('credits', None)
    IPC.send('base.ipc_uset', (user.get_id(), 'credits', user.get_setting_val('credits')))


class Activation:
    mailbox = False

    def gdo_has_permission(self, user):
        mod = self.gdo_module()
        if self.mailbox:
            return mod.can_create_mailbox(user)
        return mod.aliases_enabled() and mod.is_web_member(user)

    def address(self):
        if self.mailbox and not self._env_user.is_member():
            return f'guest-{int(self._env_user.get_id())}', self.gdo_module().mail_domain()
        name = self._env_user.get_name() or ''
        return name.lower() if name.isascii() else '', self.gdo_module().mail_domain()

    def price(self):
        key = 'credits_per_mail_acc' if self.mailbox else 'credits_per_mail_fwd'
        return int(self.gdo_module().get_config_value(key))

    def gdo_create_form(self, form):
        description = 'mail_create_description' if self.mailbox else 'mail_alias_description'
        if self.mailbox and not self._env_user.is_member():
            description = ('mail_guest_description' if self.gdo_module().can_reset_mailbox(self._env_user)
                           else 'mail_guest_create_only')
        form.text(description)
        form.add_field(GDT_Hidden('mail_price').initial(str(self.price())))
        super().gdo_create_form(form)

    def gdo_submit_button(self):
        name, domain = self.address()
        label = 'mail_create_enable' if self.mailbox else 'mail_alias_enable'
        return super().gdo_submit_button().text(label, (name + '@' + domain, self.price()), escaped=True)

    async def form_submitted(self):
        user = self._env_user
        if self.mailbox:
            current = self.param_val('gdo_password')
            password = self.param_val('mail_password')
            repeat = self.param_val('repeat_password')
            self.forget()
        if not self.gdo_has_permission(user):
            return self.err('err_mail_alias_denied')
        name, domain = self.address()
        reason = alias_error(name, domain)
        if reason:
            return self.err('err_mail_alias_' + reason)
        target = user.get_mail()
        if (not self.mailbox or user.is_member()) and not valid_target(target, domain):
            return self.err('err_mail_alias_contact')
        price = self.price()
        if self._raw_args.args.get('mail_price') != [str(price)]:
            return self.err('err_mail_alias_price')
        if self.mailbox:
            error = self.password_error(int(user.get_id()), current, password, repeat)
            if error:
                return self.err(error)
            role, op, key, fields = 'create', 'create', 'mailbox', dict(password=password)
        else:
            role, op, key, fields = 'alias', 'enable', 'alias', dict(target=target)
        address = name + '@' + domain
        try:
            with charge(user, price):
                result = await asyncio.to_thread(broker, role, op, int(user.get_id()),
                                                 domain=domain, username=name, **fields)
                if result.get(key) != address:
                    raise BrokerError()
        except BrokerError as exc:
            reason = str(exc)
            if reason not in ('linked', 'taken', 'unavailable', 'credits'):
                reason = 'unconfirmed'
            return self.err('err_mail_alias_' + reason)
        if self.mailbox:
            self.msg('msg_mail_created', (address,))
            return self.setup_result(address)
        return self.msg('msg_mail_alias_enabled', (address,))
