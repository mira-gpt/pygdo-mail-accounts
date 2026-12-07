from gdo.base.GDO_Module import GDO_Module
from gdo.core.GDT_String import GDT_String
from gdo.core.GDT_UInt import GDT_UInt
from gdo.ui.GDT_Link import GDT_Link


class module_mail_accounts(GDO_Module):
    def gdo_dependencies(self):
        return ['login', 'mail']

    def gdo_classes(self):
        from .GDO_MailResetBudget import GDO_MailResetBudget
        return [GDO_MailResetBudget]

    def gdo_admin_links(self):
        return [GDT_Link().href(self.href('provision')).text('md_mail_accounts_provision')]

    def gdo_module_config(self):
        return [
            GDT_String('imap_host').maxlen(253),
            GDT_UInt('imap_port').min(1).max(65535).initial('993'),
            GDT_String('smtp_host').maxlen(253),
            GDT_UInt('smtp_port').min(1).max(65535).initial('587'),
        ]
