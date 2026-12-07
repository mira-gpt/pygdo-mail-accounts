# PyGDO Mail Accounts

An admin creates a new mailbox and links it to one existing GDO web member.
The owner signs in over HTTPS, enters their **current GDO password**, and chooses
a **different mailbox password**. The setup page shows their mailbox address
(`mira_mail`), login name and the configured IMAP/SMTP settings. There is no
editable `mira_mail` setting and no password or reset command in Dog.

## Web setup

Install this module as `gdo/mail_accounts` with the existing PyGDO module
installer in a staging environment first. Configure `imap_host`, `imap_port`
(implicit TLS, default 993), `smtp_host`, and `smtp_port` (required STARTTLS,
default 587) to match the server. Use the **Add mailbox** admin link
(`mail_accounts.provision`); direct the owner to `mail_accounts.reset` from their
signed-in web session. The reset page uses PyGDO form CSRF protection. Password
checks are limited to five per account per hour and persisted across workers.
Ensure the web server sets the HTTPS scheme from trusted transport metadata,
does not log request bodies, and never enables debug tracebacks in production.

The owner needs a confirmed GDO contact on a different domain. Changes queue
a security notification to that contact through the normal Mail module. Set
up and verify that mail queue before deployment. Recover a lost GDO login
through the verified independent channel first, never through the mailbox
whose password is being reset. Provisioning does not transmit a password or
send a bearer reset link. An unused mailbox has an unusable password until the
linked user sets one.

## Box5 helper (not auto-installed)

`scripts/box5_mail_accounts.py` is a standalone forced command. It expects
Python 3 with PyMySQL and Dovecot's `doveadm`. The current adapter targets the
Postfix virtual-mail schema (database `postfix`, tables `users`, `domains`, and
`aliases`). Verify column names, InnoDB, unique `users.email`, and Dovecot SQL
passdb's default `SHA512-CRYPT` before using it. It stores the bare 106-character
`$6$` hash, which fits the legacy column. See [Dovecot's password scheme
documentation](https://doc.dovecot.org/main/core/config/auth/schemes.html).

1. Back up the DB and review/apply `scripts/box5_schema.sql` as a database
   administrator after testing on a clone. Use one site per mapping table.
   The workflow only creates new accounts. It cannot adopt, reassign, or
   delete mailboxes; support handles those separately.
2. Deploy the helper and `scripts/policy.py` in a root-owned, non-writable
   directory on the mail host. Use two dedicated Unix accounts with separate
   socket-authenticated DB users; neither is root. The admin role needs
   SELECT on `domains(id,domain)` and `aliases(id,source)`, plus INSERT on
   `users(domain,email,password)` and `gdo_mailbox_owner(owner_id,mailbox_id)`.
   The owner role needs SELECT on `domains(id,domain)`,
   `users(id,domain,email)`, and `gdo_mailbox_owner(owner_id,mailbox_id)`,
   plus UPDATE on `users(password)`. Neither role needs SELECT on password
   hashes or DELETE. Coordinate alias changes with provisioning.
3. Give each OS account only its role's public key and use a root-controlled
   OpenSSH forced command (with `restrict`, no PTY, no forwarding, no user
   environment). For example, an admin key's command is
   `/usr/bin/python3 -I /opt/mail-accounts/box5_mail_accounts.py admin --domain mail.example.invalid --db-user mail-gdo-admin`;
   use `owner` and the separate identity for resets/status. Install the helper
   and policy together; the helper explicitly loads that sibling under
   isolated Python. No client-supplied SSH command is accepted.
4. Put the client SSH config outside the repository and set
   `PYGDO_MAIL_ACCOUNTS_SSH_CONFIG` to its absolute path for the **web worker
   only**. See `scripts/ssh_config.example`. Pin the host key out of band. Do
   not give Dog the web worker's keys or Unix identity. The broker trusts this
   site's web worker to assert the authenticated owner ID; the mapping on the
   mail host independently determines which mailbox that ID can affect.
5. In staging, verify Alice can reset hers but cannot reset Bob's; test CSRF,
   rate limits, notification queue, failed provisioning rollback, and login
   with both old and new credentials. Check Dovecot auth caching and how you
   handle existing IMAP sessions: a new hash alone does not close sessions.
   Remove the deployment key/config to cut off the web broker if needed.

Run the local tests from the PyGDO root:

```sh
python3 -m unittest discover -s gdo/mail_accounts/tests -v
```
