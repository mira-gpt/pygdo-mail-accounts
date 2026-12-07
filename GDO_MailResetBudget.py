import time

from gdo.base.Application import Application
from gdo.base.DBLock import DBLock
from gdo.base.GDO import GDO
from gdo.core.GDT_UInt import GDT_UInt


class GDO_MailResetBudget(GDO):
    def gdo_columns(self):
        return [
            GDT_UInt('budget_user').bytes(8).primary(),
            GDT_UInt('budget_start').bytes(8).not_null(),
            GDT_UInt('budget_count').not_null(),
        ]

    @classmethod
    def take(cls, user_id):
        # Count failed re-authentication too, and commit before checking the password.
        db = Application.db()
        with DBLock(f'mail-reset:{int(user_id)}', 2):
            db.begin()
            try:
                now = int(time.time())
                row = cls.table().select().where(
                    f'budget_user={int(user_id)}').nocache().first().exec().fetch_object()
                if row is None:
                    cls.blank({'budget_user': str(user_id), 'budget_start': str(now),
                               'budget_count': '1'}).insert()
                elif now >= int(row.gdo_val('budget_start')) + 3600:
                    row.save_vals({'budget_start': str(now), 'budget_count': '1'})
                else:
                    count = int(row.gdo_val('budget_count'))
                    if count >= 5:
                        db.commit()
                        return False
                    row.save_val('budget_count', str(count + 1))
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return True
