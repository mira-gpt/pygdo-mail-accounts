-- Apply only after confirming the aliases schema and transaction support.
CREATE TABLE postfix.gdo_alias_owner (
    owner_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    source VARCHAR(100) CHARACTER SET ascii NOT NULL UNIQUE
) ENGINE=InnoDB;
