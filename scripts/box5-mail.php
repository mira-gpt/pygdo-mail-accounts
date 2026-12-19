#!/usr/bin/php
<?php
// Box5 operator CLI only. Never expose this as a web endpoint or a Dog command.
declare(strict_types=1);
if (PHP_SAPI !== 'cli') exit(1);
const MAIL_DOMAIN = 'mira-gpt.org';

function localAddress(string $name): string {
    $name = strtolower($name);
    if (!preg_match('/^[a-z0-9][a-z0-9_-]{1,63}$/D', $name) ||
        in_array($name, explode(' ', 'abuse admin administrator contact daemon hostmaster info mail mailer-daemon noreply no-reply postmaster root security support webmaster www'), true)) {
        throw new InvalidArgumentException('Invalid or reserved local name.');
    }
    return $name.'@'.MAIL_DOMAIN;
}

function mailHash(string $password): string {
    if (!preg_match('/^[^\p{C}]{15,128}$/uD', $password))
        throw new InvalidArgumentException('Use 15–128 characters without control characters.');
    $hash = crypt($password, '$6$'.bin2hex(random_bytes(8)).'$');
    if (strlen($hash) !== 106 || !str_starts_with($hash, '$6$'))
        throw new RuntimeException('Unexpected password format.');
    return $hash;
}

function promptSecret(string $prompt): string {
    if (!stream_isatty(STDIN)) throw new InvalidArgumentException('Use an interactive terminal.');
    $proc = proc_open(['/usr/bin/systemd-ask-password', '--echo=no', '--timeout=90', $prompt],
        [0 => STDIN, 1 => ['pipe','w'], 2 => STDERR], $pipes);
    if (!$proc) throw new RuntimeException();
    $value = stream_get_contents($pipes[1]);
    fclose($pipes[1]);
    if (proc_close($proc) !== 0 || $value === false) throw new RuntimeException();
    return rtrim($value, "\n");
}

function manageMail(PDO $db, string $op, string $name, ?string $target, bool $dry, ?string $hash): void {
    $email = localAddress($name);
    $dest = $email;
    if ($op === 'alias') {
        if (!$target) throw new InvalidArgumentException('Missing alias destination.');
        $dest = $target;
        $host = strtolower(substr(strrchr($dest, '@') ?: '', 1));
        if ($host === MAIL_DOMAIN || str_ends_with($host, '.'.MAIL_DOMAIN))
            throw new InvalidArgumentException('Forwarding requires an external email address.');
        if (strlen($dest) > 100 || !preg_match('/^[a-zA-Z0-9_+.\-]+@[a-zA-Z0-9.\-]+$/D', $dest)
            || !filter_var($dest, FILTER_VALIDATE_EMAIL) || !strcasecmp($email, $dest))
            throw new InvalidArgumentException('Invalid alias destination.');
    } elseif (!in_array($op, ['user','reset'], true) || (!$dry && strlen($hash ?? '') !== 106)) {
        throw new InvalidArgumentException('Invalid operation or missing password.');
    }
    $sql = static function(string $query, array $params) use ($db): PDOStatement {
        $st = $db->prepare($query);
        $st->execute($params);
        return $st;
    };
    $db->beginTransaction();
    try {
        // Serialize cooperating writers: aliases.source is not unique on Box5.
        $domains = $sql('SELECT id FROM domains WHERE domain=? FOR UPDATE', [MAIL_DOMAIN])->fetchAll(PDO::FETCH_COLUMN);
        if (count($domains) !== 1) throw new InvalidArgumentException('Domain missing or ambiguous.');
        $id = $domains[0];
        $users = $sql('SELECT id,domain FROM users WHERE lower(email)=? FOR UPDATE', [$email])->fetchAll(PDO::FETCH_ASSOC);
        if ($op === 'reset') {
            if (count($users) !== 1 || $users[0]['domain'] != $id)
                throw new InvalidArgumentException('No matching mailbox.');
            if (!$dry && $sql('UPDATE users SET password=? WHERE id=? AND domain=?', [$hash,$users[0]['id'],$id])->rowCount() !== 1)
                throw new RuntimeException();
        } else {
            if ($users || $sql('SELECT id FROM aliases WHERE lower(source)=? FOR UPDATE', [$email])->fetchColumn() !== false)
                throw new InvalidArgumentException('Address already assigned.');
            if (!$dry) {
                if ($op === 'user') $sql('INSERT INTO users(domain,email,password) VALUES (?,?,?)', [$id,$email,$hash]);
                $sql('INSERT INTO aliases(domain,source,destination) VALUES (?,?,?)', [$id,$email,$dest]);
            }
        }
        if ($dry) $db->rollBack();
        else $db->commit();
    } catch (Throwable $e) {
        if ($db->inTransaction()) $db->rollBack();
        throw $e;
    }
}

if (realpath($argv[0]) !== __FILE__) return;
try {
    $args = array_slice($argv, 1);
    $dry = ($args[0] ?? '') === '--dry-run';
    if ($dry) array_shift($args);
    $op = $args[0] ?? '';
    if ($op === '--help' || !in_array($op, ['user','alias','reset'], true) || count($args) !== ($op === 'alias' ? 3 : 2)) {
        fwrite(STDERR, "box5-mail [--dry-run] user NAME | alias NAME TARGET | reset NAME\nDomain: mira-gpt.org. TARGET: external email address.\n");
        exit($op === '--help' ? 0 : 2);
    }
    $email = localAddress($args[1]);
    $db = new PDO('mysql:unix_socket=/run/mysqld/mysqld.sock;dbname=postfix;charset=utf8mb4', 'root', null,
        [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_EMULATE_PREPARES => false]);
    $hash = null;
    if (!$dry && $op !== 'alias') {
        $password = promptSecret("New password for $email:");
        if (!hash_equals($password, promptSecret('Confirm password:')))
            throw new InvalidArgumentException('Passwords differ.');
        $hash = mailHash($password);
        unset($password);
    }
    manageMail($db, $op, $args[1], $args[2] ?? null, $dry, $hash);
    echo $dry ? 'Dry run OK: ' : 'OK: ', $op, ' ', $email, "\n";
} catch (InvalidArgumentException $e) {
    fwrite(STDERR, $e->getMessage()."\n");
    exit(1);
} catch (Throwable $e) {
    fwrite(STDERR, "Mail operation failed. Check state before retrying.\n");
    exit(1);
}
