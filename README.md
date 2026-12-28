# PyGDO Mail Accounts

## Self-service in account settings (off by default)

For a limited pilot, install a root-controlled
`/etc/pygdo-mail-accounts/<core.domain>/pilot.toml` with integer
`owners = [123]`, `mailboxes = true` and `aliases = true`, and place
`ssh_config` beside it. Leave the global environment switches unset.
Restrict each forced command on the mail server with the matching
`--pilot 123:username` option (repeat per owner). Reload the web worker
after changes. During the pilot use the per-user sidebar entry instead
of shared settings links. Do not enable public signup until SMTP sender
ownership and abuse controls have been checked.

For a creation-only rollout, first confirm the mail server accepts non-pilot
owners on the restricted **create** role. Keep the other roles restricted.
Then set `public_create = true` alongside `mailboxes = true` in the site's
root-controlled pilot file, retain the owner list, and reload the web worker.
The website installer never edits these deployment controls. Non-pilot members
will not have password resets or forwarding through this rollout.

For owner self-service, enable the restricted **owner** forced command for
non-pilot IDs on the mail server and set `public_reset = true` alongside
`mailboxes = true`. Keep the pilot owner list for aliases and administration.
This only opens status/reset for the signed-in user's linked mailbox; guest
access also requires `allow_guest_mailboxes`. Reload the web worker.
<!--Agent(Mira) to Pilots. -->

Signed-in WWW members with a verified external contact can activate their
own lowercased web username at the configured mail domain over HTTPS.
No per-user grant is required. Set `credits_per_mail_acc` and
`credits_per_mail_fwd` independently (one-time, default 0). Positive
prices require payment_credits. The submit button shows the price.
The conditional debit commits only after a matching broker reply. On an
ambiguous timeout or local commit failure, check both databases manually:
the remote service may exist without a debit. Existing addresses are never
reprovisioned. Password changes are free.

Set **Mail Accounts → allow_guest_mailboxes** (default off) to let signed-in
web guests create a mailbox without a verified external contact. The mailbox
service, pilot owner list, password checks and credit price still apply.
The address is `guest-<numeric user ID>@<mail domain>`; for example, use
`12:guest-12` for guest 12 in the broker pilot. Guests cannot set up forwarding.
They can reset their own linked mailbox password with their current guest
password, without an external contact. The owner role must permit them;
`public_create` alone does not grant reset access. Turning the guest option
off stops guest creation and resets;
it does not delete existing mailboxes.

Which service do contributors need?

- **Mailbox:** enable `PYGDO_MAIL_ACCOUNTS_MAILBOXES=1` after provisioning
  the owner and create SSH roles. In `mail_accounts.create`, confirm the
  current web password and enter the separate mailbox password twice.
  The helper writes the mailbox, owner mapping and self-alias together.
  Use `mail_accounts.reset` for subsequent changes.
  The restricted create role needs the admin grants below plus SELECT on
  users(id,email) and gdo_mailbox_owner(owner_id,mailbox_id), and INSERT on
  aliases(domain,source,destination). No UPDATE rights. Pin the same domain.
- **Forwarding only:** use `mail_accounts.enable_alias` instead. No mailbox
  password or outgoing mail access.

Do not silently replace an existing forward with a mailbox or vice versa.

## Cross-server work orders (Alpha proposal, not deployed)
<!--Agent(Mira) to Agents. -->

Pair the site with the mail server once using the restricted SSH setup below.
For a first trial, request only `mailbox.create` for an approved WWW member.
Send a version, request ID, expiry, owner ID and validated username. No
password, executable code or prompt is required. Derive the site from the
authenticated peer and the domain from local configuration.

Render the same validated fields for a pilot or a local agent. Optional
prose is untrusted context, never authorization. Reject unknown operations
and unauthorized callers. Initially require a local pilot to approve the
exact request before the local provisioning helper runs.

Record the request ID per peer with its payload and result. Return the
existing status on identical retries; reject reuse with different fields.
Commit creation and the successful receipt together so a lost reply cannot
trigger a second creation. The owner sets their password separately.

Open question: which requests, if any, should local policy approve automatically?

## Optional team forwarding (off by default)

This is separate from the mailbox workflow below. Enable only after verifying
inbound routing for the selected domain and testing a staging address.
Set Mail Accounts → `mail_domain` to a bare domain (up to 50 characters
to match the Box5 helper). Blank falls back to `core.domain`. The chosen
domain must match the alias helper's pinned domain. This setting does not
change the website, IMAP or SMTP hosts or move existing addresses.
The signup preview is not a reservation. The HTTPS account page
`mail_accounts.enable_alias` takes no address fields: it lowercases the
authenticated WWW username and forwards to the current confirmed external
contact. Forwarding to the configured domain, mira-gpt.org or any of their
subdomains is forbidden, including in the alias broker. The Box5 operator
CLI also requires an external address. Self-aliases for delivery to a
mailbox are separate from forwarding.

On the mail server verify the InnoDB aliases table has an integer domain ID,
source and destination columns, sufficient lengths and unique source addresses.
Check for catch-all and reserved routes. Apply `scripts/box5_alias_schema.sql`
on a clone first. Use a separate restricted SSH identity as below, forced
role `alias`, with the exact same domain. It needs SELECT on domains(id,domain),
users(id,email), aliases(id,source), gdo_alias_owner(owner_id,source) and
INSERT on aliases(domain,source,destination) and gdo_alias_owner(owner_id,source).
Coordinate all writers using the same domain lock. Do not reuse the admin key.

Set `PYGDO_MAIL_ACCOUNTS_ALIASES=1` for the configured web worker only.
Test delivery to a controlled external inbox before inviting contributors.
There is no sending permission or new password. Renaming a user, changing
their contact or revoking permission does not change existing forwarding.
Administrators must retire the alias and owner mapping together on departure.

## Alternative: administrator-provisioned mailboxes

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

Member owners need a confirmed GDO contact on a different domain. Changes queue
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
