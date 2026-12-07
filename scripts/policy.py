"""Shared validation for the web forms and the standalone mailbox broker."""
import re
import unicodedata


LOCAL_PART = re.compile(r'[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9][a-z0-9_-]*)*', re.ASCII)


def valid_local(value):
    return isinstance(value, str) and len(value) <= 64 and LOCAL_PART.fullmatch(value) is not None


def valid_password(value):
    return (isinstance(value, str) and 15 <= len(value) <= 128
            and all(unicodedata.category(char)[0] != 'C' for char in value))


def external_contact(contact, mailbox):
    if not contact or '@' not in contact or '@' not in mailbox:
        return False
    return contact.rsplit('@', 1)[1].rstrip('.').casefold() != mailbox.rsplit('@', 1)[1].casefold()
