"""Use two independently restricted, deployment-owned SSH identities."""
import json
import os
import subprocess


class BrokerError(Exception):
    pass


def broker(role, operation, owner, **fields):
    config = os.environ.get('PYGDO_MAIL_ACCOUNTS_SSH_CONFIG')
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
    if not isinstance(response, dict) or response.get('ok') is not True:
        raise BrokerError()
    if operation in ('status', 'reset') and not isinstance(response.get('mailbox'), str):
        raise BrokerError()
    return response
