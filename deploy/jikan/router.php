<?php
// Private adapter for the subset of Jikan v4 consumed by Addiction.
declare(strict_types=1);
require __DIR__.'/vendor/autoload.php';

use Jikan\MyAnimeList\MalClient;
use Jikan\Request\Anime\AnimeRequest;
use Jikan\Request\Seasonal\SeasonalRequest;
use Jikan\Request\Search\AnimeSearchRequest;
use Jikan\Request\Producer\ProducerRequest;
use Jikan\Request\Producer\ProducersRequest;

function reply(int $status, array $value): never {
    http_response_code($status);
    header('Content-Type: application/json');
    echo json_encode($value, JSON_INVALID_UTF8_SUBSTITUTE | JSON_UNESCAPED_UNICODE);
    exit;
}

// PHP's single worker serializes cache misses, including studio and title requests.
function cached(string $key, int $ttl, callable $load): array {
    $path = '/tmp/'.hash('sha256', $key);
    if (is_file($path) && filemtime($path) + $ttl > time()) {
        $value = json_decode((string)file_get_contents($path), true);
        if (is_array($value)) return $value;
    }
    $last = (float)@file_get_contents('/tmp/last');
    $wait = $last + 0.55 - microtime(true);
    if ($wait > 0) usleep((int)($wait * 1000000));
    file_put_contents('/tmp/last', (string)microtime(true));
    $value = $load();
    if (random_int(1, 100) === 1 || disk_free_space('/tmp') < 2097152) {
        foreach (glob('/tmp/????????????????????????????????????????????????????????????????') as $file) {
            if (filemtime($file) < time() - 86400) unlink($file);
        }
    }
    if (disk_free_space('/tmp') > 1048576) file_put_contents($path, json_encode($value, JSON_INVALID_UTF8_SUBSTITUTE));
    return $value;
}

function titles(array $items): array {
    return array_map(fn($v) => ['type'=>$v->getType(), 'title'=>$v->getTitle()], $items);
}
function names(array $items): array {
    return array_map(fn($v) => ['mal_id'=>$v->getMalId(), 'name'=>$v->getName()], $items);
}
function anime(object $a, bool $detail): array {
    $start = $detail ? $a->getAired()?->getFrom() : $a->getStartDate();
    $image = $a->getImages()?->getJpg();
    $row = [
        'mal_id'=>$a->getMalId(), 'title'=>$a->getTitle(), 'type'=>$a->getType(),
        'year'=>$start ? (int)$start->format('Y') : null,
        'score'=>$a->getScore(), 'episodes'=>$a->getEpisodes(), 'synopsis'=>$a->getSynopsis(),
        'images'=>['jpg'=>['image_url'=>$image?->getImageUrl(), 'large_image_url'=>$image?->getLargeImageUrl()]],
    ];
    if (!$detail) return $row;
    return $row + [
        'titles'=>titles($a->getTitles()), 'title_japanese'=>$a->getTitleJapanese(),
        'source'=>$a->getSource(), 'scored_by'=>$a->getScoredBy(), 'favorites'=>$a->getFavorites(),
        'popularity'=>$a->getPopularity(), 'studios'=>names($a->getStudios()),
        'genres'=>names($a->getGenres()), 'themes'=>names($a->getThemes()),
        'demographics'=>names($a->getDemographics()), 'explicit_genres'=>names($a->getExplicitGenres()),
    ];
}

$path = parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
if ($_SERVER['REQUEST_METHOD'] !== 'GET') reply(405, []);
if ($path === '/health') reply(200, ['ok'=>true]);
$q = is_string($_GET['q'] ?? null) ? trim($_GET['q']) : '';
$client = new MalClient();
try {
    if (preg_match('~^/v4/seasons/(20[0-9]{2})/(winter|spring|summer|fall)$~D', $path, $m)) {
        $data = cached("season:$m[1]:$m[2]", 1800, function () use ($client, $m) {
            $items = $client->getSeasonal(new SeasonalRequest((int)$m[1], $m[2]))->getAnime();
            $rows = [];
            foreach ($items as $a) {
                if ($a->isContinuing() || $a->isR18()) continue;
                $rows[] = [
                    'mal_id'=>$a->getMalId(), 'title'=>$a->getTitle(), 'type'=>$a->getType(),
                    'episodes'=>$a->getEpisodes(), 'aired'=>['from'=>$a->getAiringStart()?->format('Y-m-d')],
                    'images'=>['jpg'=>['image_url'=>$a->getImages()->getJpg()?->getImageUrl()]],
                ];
            }
            return $rows;
        });
        reply(200, ['data'=>$data, 'pagination'=>['has_next_page'=>false]]);
    } elseif (preg_match('~^/v4/anime/([1-9][0-9]{0,7})(?:/full)?$~D', $path, $m)) {
        $id = (int)$m[1];
        $data = cached("anime:$id", 21600, fn()=>anime($client->getAnime(new AnimeRequest($id)), true));
    } elseif (preg_match('~^/v4/producers/([1-9][0-9]{0,7})/full$~D', $path, $m)) {
        $id = (int)$m[1];
        $data = cached("studio:$id", 86400, function() use ($client,$id) {
            $p = $client->getProducer(new ProducerRequest($id));
            return [
                'mal_id'=>$p->getMalId(), 'titles'=>titles($p->getTitles()), 'about'=>$p->getAbout(),
                'established'=>$p->getEstablished()?->format('Y-m-d'),
                'external'=>array_map(fn($l)=>['name'=>$l->getName(),'url'=>$l->getUrl()], $p->getExternalLinks()),
                'images'=>['jpg'=>['image_url'=>$p->getImages()?->getJpg()?->getImageUrl()]],
            ];
        });
    } elseif ($q !== '' && strlen($q) <= 400 && $path === '/v4/producers') {
        $all = cached('producers', 86400, fn()=>array_map(fn($p)=>[
            'mal_id'=>$p->getMalId(), 'titles'=>[['title'=>$p->getName()]],
        ], $client->getProducers(new ProducersRequest())->getProducers()));
        $data = array_values(array_filter($all, fn($p)=>strcasecmp(trim($p['titles'][0]['title']), $q) === 0));
    } elseif ($q !== '' && strlen($q) <= 400 && $path === '/v4/anime') {
        $data = cached("search:$q", 600, fn()=>array_map(fn($a)=>anime($a,false),
            array_slice($client->getAnimeSearch(new AnimeSearchRequest($q))->getResults(),0,25)));
    } else {
        reply(404, []);
    }
    reply(200, ['data'=>$data]);
} catch (Throwable $e) {
    error_log(get_class($e).' at '.basename($e->getFile()).':'.$e->getLine());
    reply(in_array($e->getCode(), [404,429], true) ? $e->getCode() : 502, ['error'=>'MAL lookup failed']);
}
