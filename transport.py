"""Use independently restricted, deployment-owned SSH identities."""
import json
import os
import subprocess
import re
import tomllib
from functools import lru_cache
from pathlib import Path

from gdo.base.Application import Application


@lru_cache(maxsize=8)
def site_config(domain):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*', domain):
        return {}
    directory = Path('/etc/pygdo-mail-accounts') / domain
    try:
        with (directory / 'pilot.toml').open('rb') as fp:
            settings = tomllib.load(fp)
    except (OSError, ValueError):
        return {}
    if not settings.get('owners'):
        return {}
    return dict(settings, ssh_config=str(directory / 'ssh_config'))


def pilot():
    return site_config(Application.domain()) if Application.IS_HTTP else {}


def pilot_allows(settings, owner, role):
    if not settings or int(owner) in settings['owners']:
        return True
    flag = {'create': 'public_create', 'owner': 'public_reset'}.get(role)
    return bool(flag and settings.get('mailboxes') is True and settings.get(flag) is True)


class BrokerError(Exception):
    pass


def broker(role, operation, owner, **fields):
    settings = pilot()
    if not pilot_allows(settings, owner, role):
        raise BrokerError()
    config = settings.get('ssh_config') or os.environ.get('PYGDO_MAIL_ACCOUNTS_SSH_CONFIG')
    if not config or not os.path.isabs(config):
        raise BrokerError()
    request = json.dumps(dict(op=operation, owner=int(owner), **fields))
    try:
        result = subprocess.run(
            ['/usr/bin/ssh', '-F', config, '-T', '-o', 'BatchMode=yes',
             '-o', 'StrictHostKeyChecking=yes', '-o', 'ClearAllForwardings=yes',
             '-o', 'ConnectTimeout=4', 'mail-accounts-' + role],
            input=request + '\n', text=True, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=True, timeout=9,
        )
        response = json.loads(result.stdout)
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        raise BrokerError() from None
    if role in ('alias', 'create') and isinstance(response, dict) and response.get('ok') is False:
        if response.get('error') in ('taken', 'linked'):
            raise BrokerError(response['error'])
    if not isinstance(response, dict) or response.get('ok') is not True:
        raise BrokerError()
    if operation in ('status', 'reset') and not isinstance(response.get('mailbox'), str):
        raise BrokerError()
    return response
