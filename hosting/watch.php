<?php
declare(strict_types=1);

/**
 * Persist watched product art_ids (kept beyond the 6-month receipt window).
 * GET  → JSON { "watched": ["…"] }
 * POST → action=add|remove (default add), then redirect.
 */

$dir = __DIR__ . '/private';
$file = $dir . '/watched_art_ids';

if (!is_dir($dir) && !mkdir($dir, 0750, true) && !is_dir($dir)) {
    http_response_code(500);
    header('Content-Type: text/plain; charset=utf-8');
    echo 'cannot create private dir';
    exit;
}

/**
 * @return list<string>
 */
function read_ids(string $file): array
{
    if (!is_file($file)) {
        return [];
    }
    $ids = [];
    foreach (file($file, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES) ?: [] as $line) {
        $line = trim($line);
        if ($line === '' || str_starts_with($line, '#')) {
            continue;
        }
        $ids[$line] = true;
    }
    return array_keys($ids);
}

/**
 * @param list<string> $ids
 */
function write_ids(string $file, array $ids): void
{
    $ids = array_values(array_unique($ids));
    sort($ids, SORT_STRING);
    $body = $ids === [] ? '' : implode("\n", $ids) . "\n";
    if (file_put_contents($file, $body, LOCK_EX) === false) {
        http_response_code(500);
        header('Content-Type: text/plain; charset=utf-8');
        echo 'write failed';
        exit;
    }
}

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

if ($method === 'GET') {
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode(['watched' => read_ids($file)], JSON_UNESCAPED_UNICODE);
    exit;
}

if ($method === 'POST') {
    $artId = trim((string) ($_POST['art_id'] ?? ''));
    $action = trim((string) ($_POST['action'] ?? 'add'));
    if ($artId === '' || preg_match('/^[A-Za-z0-9._:-]{1,128}$/', $artId) !== 1) {
        http_response_code(400);
        header('Content-Type: text/plain; charset=utf-8');
        echo 'bad art_id';
        exit;
    }
    if (!in_array($action, ['add', 'remove'], true)) {
        http_response_code(400);
        header('Content-Type: text/plain; charset=utf-8');
        echo 'bad action';
        exit;
    }

    $ids = read_ids($file);
    if ($action === 'add' && !in_array($artId, $ids, true)) {
        $ids[] = $artId;
        write_ids($file, $ids);
    }
    if ($action === 'remove') {
        $ids = array_values(array_filter($ids, static fn(string $id): bool => $id !== $artId));
        write_ids($file, $ids);
    }

    $redirect = (string) ($_POST['redirect'] ?? './');
    if ($redirect === '' || str_contains($redirect, "\n") || str_contains($redirect, "\r")) {
        $redirect = './';
    }
    header('Location: ' . $redirect, true, 303);
    exit;
}

http_response_code(405);
header('Allow: GET, POST');
header('Content-Type: text/plain; charset=utf-8');
echo 'method not allowed';
