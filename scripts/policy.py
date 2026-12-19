"""Shared validation for the web forms and the standalone mailbox broker."""
import re
import unicodedata


LOCAL_PART = re.compile(r'[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9][a-z0-9_-]*)*', re.ASCII)
RESERVED = frozenset('abuse admin administrator contact daemon hostmaster info mail mailer-daemon '
                     'noreply no-reply postmaster root security support webmaster www'.split())


def alias_error(username, domain):
    if not valid_local(username) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{1,63}', username):
        return 'invalid'
    if username in RESERVED:
        return 'reserved'
    if not isinstance(domain, str) or not re.fullmatch(r'[a-z0-9.-]{1,50}', domain) or len(username + '@' + domain) > 100:
        return 'invalid'
    return None


def valid_target(address, domain):
    # One external address only: never allow a list, pipe, file or local alias loop.
    if not isinstance(address, str) or len(address) > 96 or not address.isascii():
        return False
    local, _, host = address.partition('@')
    host = host.casefold().rstrip('.')
    for blocked in (domain.casefold().rstrip('.'), 'mira-gpt.org'):
        if host == blocked or host.endswith('.' + blocked):
            return False
    return (re.fullmatch(r'[A-Za-z0-9_+-]+(?:\.[A-Za-z0-9_+-]+)*', local) is not None
            and re.fullmatch(r'(?:[a-zA-Z0-9][a-zA-Z0-9-]*\.)+[a-zA-Z]{2,}', host) is not None
            and external_contact(address, 'alias@' + domain))


def valid_local(value):
    return isinstance(value, str) and len(value) <= 64 and LOCAL_PART.fullmatch(value) is not None


def valid_password(value):
    return (isinstance(value, str) and 15 <= len(value) <= 128
            and all(unicodedata.category(char)[0] != 'C' for char in value))


def external_contact(contact, mailbox):
    if not contact or '@' not in contact or '@' not in mailbox:
        return False
    return contact.rsplit('@', 1)[1].rstrip('.').casefold() != mailbox.rsplit('@', 1)[1].casefold()
