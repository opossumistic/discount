<?php
declare(strict_types=1);

/**
 * Hetzner cron → GitHub workflow_dispatch (Deploy static dashboard).
 *
 * CLI only — not for HTTP. Token file (one line, never commit):
 *   private/.github_dispatch_token
 *
 * Cron example (adjust user path + php binary):
 *   17 6 * * * /usr/bin/php84 /usr/www/users/<user>/public_html/discount/private/dispatch-gha.php
 */

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    header('Content-Type: text/plain; charset=utf-8');
    echo "CLI only\n";
    exit(1);
}

const REPO = 'opossumistic/discount';
const WORKFLOW = 'deploy.yml';
const REF = 'main';

$dir = __DIR__;
$tokenFile = $dir . '/.github_dispatch_token';
$logFile = $dir . '/dispatch.log';

function log_line(string $logFile, string $message): void
{
    $line = sprintf("[%s] %s\n", gmdate('Y-m-d\TH:i:s\Z'), $message);
    @file_put_contents($logFile, $line, FILE_APPEND | LOCK_EX);
    fwrite(STDERR, $line);
}

if (!is_file($tokenFile) || !is_readable($tokenFile)) {
    log_line($logFile, 'ERROR missing or unreadable .github_dispatch_token');
    exit(1);
}

$token = trim((string) file_get_contents($tokenFile));
if ($token === '' || str_starts_with($token, '#')) {
    log_line($logFile, 'ERROR empty token in .github_dispatch_token');
    exit(1);
}

$url = sprintf(
    'https://api.github.com/repos/%s/actions/workflows/%s/dispatches',
    REPO,
    WORKFLOW
);

$payload = json_encode(['ref' => REF], JSON_THROW_ON_ERROR);

$ch = curl_init($url);
if ($ch === false) {
    log_line($logFile, 'ERROR curl_init failed');
    exit(1);
}

curl_setopt_array($ch, [
    CURLOPT_POST => true,
    CURLOPT_HTTPHEADER => [
        'Accept: application/vnd.github+json',
        'Authorization: Bearer ' . $token,
        'X-GitHub-Api-Version: 2022-11-28',
        'User-Agent: discount-hetzner-dispatch',
        'Content-Type: application/json',
    ],
    CURLOPT_POSTFIELDS => $payload,
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_TIMEOUT => 30,
]);

$body = curl_exec($ch);
$errno = curl_errno($ch);
$error = curl_error($ch);
$status = (int) curl_getinfo($ch, CURLINFO_HTTP_CODE);
curl_close($ch);

if ($errno !== 0) {
    log_line($logFile, "ERROR curl {$errno}: {$error}");
    exit(1);
}

// Classic success is 204 No Content; newer API versions may return 2xx with body.
if ($status < 200 || $status >= 300) {
    $snippet = is_string($body) ? substr(trim($body), 0, 300) : '';
    log_line($logFile, "ERROR HTTP {$status} {$snippet}");
    exit(1);
}

log_line($logFile, "OK dispatched workflow={$WORKFLOW} ref={$REF} http={$status}");
exit(0);
