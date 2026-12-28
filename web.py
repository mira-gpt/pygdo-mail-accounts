from urllib.parse import parse_qsl

from gdo.base.Application import Application
from gdo.core.GDT_Password import GDT_Password
from gdo.core.GDT_Secret import GDT_Secret
from gdo.form.MethodForm import MethodForm


class Secret(GDT_Secret):
    def html_value(self):
        return ''


class MailWebForm(MethodForm):
    @classmethod
    def gdo_trigger(cls):
        return ''

    def gdo_connectors(self):
        return 'web'

    def gdo_transactional(self):
        return False

    def gdo_create_form(self, form):
        form.href(self.href())
        super().gdo_create_form(form)

    def allowed_account(self, user):
        return user.is_member()

    def gdo_execute(self):
        if not (Application.IS_HTTP and Application.is_tls() and Application.is_html()
                and self._env_user.is_authenticated() and self.allowed_account(self._env_user)
                and not self._env_user.is_deleted()):
            Application.status('403 Forbidden')
            return self.empty()
        Application.header('Cache-Control', 'no-store')
        Application.header('Referrer-Policy', 'no-referrer')
        if Application.get_request_method() != 'POST':
            return self.render_page()
        # Never accept password fields carried in the URL or allow file uploads.
        environ = Application.storage('environ', {})
        try:
            query = parse_qsl(environ.get('QUERY_STRING', ''), keep_blank_values=True, max_num_fields=100)
        except ValueError:
            query = [('gdo_password', '')]
        routes = [value for name, value in query if name == '_url']
        path = environ.get('REQUEST_URI', environ.get('PATH_INFO', '')).split('?', 1)[0]
        canonical = f'mail_accounts.{type(self).__name__}.html'
        route_ok = all(route.rsplit('/', 1)[-1] == canonical for route in (routes or [path]))
        if any(name.split('[', 1)[0] in ('gdo_password', 'mail_password', 'repeat_password')
               for name, _ in query) or 'flowField' in self._raw_args.args or not route_ok:
            Application.status('400 Bad Request')
            return self.empty()
        return super().gdo_execute()

    def forget(self):
        for name in ('gdo_password', 'mail_password', 'repeat_password'):
            if field := self.parameter(name):
                field.val(None)
            self._raw_args.args.pop(name, None)

    def form_invalid(self):
        self.forget()
        return super().form_invalid()

    def reauthenticated(self, password):
        stored = self._env_user.get_setting_val('password')
        try:
            return bool(stored and password and GDT_Password.check(stored, password))
        except (ValueError, UnicodeError):
            return False
