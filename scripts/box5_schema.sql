-- Installer only. Use InnoDB for users and this table so provisioning is atomic.
-- One PyGDO site per owner table; never use staging credentials against production.
CREATE TABLE postfix.gdo_mailbox_owner (
    owner_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    mailbox_id INT NOT NULL UNIQUE,
    CONSTRAINT gdo_mailbox_owner_user_fk FOREIGN KEY (mailbox_id)
        REFERENCES postfix.users (id) ON DELETE CASCADE
) ENGINE=InnoDB;
