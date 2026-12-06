<?php
declare(strict_types=1);

/**
 * Persist EAN → art_id map for barcode scan confirmations.
 * GET  → JSON { "map": { "20011581": "135167", … } }
 * POST → JSON body { "ean", "art_id", "action": "add"|"remove" }
 *       or form fields ean, art_id, action
 */

$dir = __DIR__ . '/private';
$file = $dir . '/ean_map';

if (!is_dir($dir) && !mkdir($dir, 0750, true) && !is_dir($dir)) {
    http_response_code(500);
    header('Content-Type: text/plain; charset=utf-8');
    echo 'cannot create private dir';
    exit;
}

/**
 * @return array<string, string>
 */
function read_map(string $file): array
{
    if (!is_file($file)) {
        return [];
    }
    $map = [];
    foreach (file($file, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES) ?: [] as $line) {
        $line = trim($line);
        if ($line === '' || str_starts_with($line, '#') || !str_contains($line, '=')) {
            continue;
        }
        [$ean, $artId] = explode('=', $line, 2);
        $ean = normalize_ean($ean);
        $artId = trim($artId);
        if ($ean !== '' && $artId !== '') {
            $map[$ean] = $artId;
        }
    }
    return $map;
}

/**
 * @param array<string, string> $map
 */
function write_map(string $file, array $map): void
{
    ksort($map, SORT_STRING);
    $lines = [];
    foreach ($map as $ean => $artId) {
        $lines[] = $ean . '=' . $artId;
    }
    $body = $lines === [] ? '' : implode("\n", $lines) . "\n";
    if (file_put_contents($file, $body, LOCK_EX) === false) {
        http_response_code(500);
        header('Content-Type: application/json; charset=utf-8');
        echo json_encode(['ok' => false, 'error' => 'write failed']);
        exit;
    }
}

function normalize_ean(string $value): string
{
    $digits = preg_replace('/\D+/', '', $value) ?? '';
    if ($digits === '') {
        return '';
    }
    if (strlen($digits) > 13) {
        $digits = substr($digits, -13);
    }
    while (strlen($digits) > 8 && str_starts_with($digits, '0')) {
        $digits = substr($digits, 1);
    }
    return $digits;
}

function json_out(array $payload, int $code = 200): void
{
    http_response_code($code);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode($payload, JSON_UNESCAPED_UNICODE);
    exit;
}

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

if ($method === 'GET') {
    json_out(['map' => read_map($file)]);
}

if ($method === 'POST') {
    $contentType = $_SERVER['CONTENT_TYPE'] ?? $_SERVER['HTTP_CONTENT_TYPE'] ?? '';
    $ean = '';
    $artId = '';
    $action = 'add';
    if (str_contains(strtolower($contentType), 'application/json')) {
        $raw = file_get_contents('php://input') ?: '';
        $data = json_decode($raw, true);
        if (!is_array($data)) {
            json_out(['ok' => false, 'error' => 'bad json'], 400);
        }
        $ean = normalize_ean((string) ($data['ean'] ?? ''));
        $artId = trim((string) ($data['art_id'] ?? ''));
        $action = trim((string) ($data['action'] ?? 'add'));
    } else {
        $ean = normalize_ean((string) ($_POST['ean'] ?? ''));
        $artId = trim((string) ($_POST['art_id'] ?? ''));
        $action = trim((string) ($_POST['action'] ?? 'add'));
    }

    if ($ean === '' || strlen($ean) < 8 || strlen($ean) > 14) {
        json_out(['ok' => false, 'error' => 'bad ean'], 400);
    }
    if ($action === 'add' && ($artId === '' || preg_match('/^[A-Za-z0-9._:-]{1,128}$/', $artId) !== 1)) {
        json_out(['ok' => false, 'error' => 'bad art_id'], 400);
    }
    if (!in_array($action, ['add', 'remove'], true)) {
        json_out(['ok' => false, 'error' => 'bad action'], 400);
    }

    $map = read_map($file);
    if ($action === 'add') {
        $map[$ean] = $artId;
    } else {
        unset($map[$ean]);
    }
    write_map($file, $map);
    json_out(['ok' => true, 'map' => $map]);
}

http_response_code(405);
header('Allow: GET, POST');
header('Content-Type: text/plain; charset=utf-8');
echo 'method not allowed';
