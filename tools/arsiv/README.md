# lumbuz-arsiv

Lumbuz arşivinin sağlığına bakan komut satırı aracı. Film ve dizi klasörlerini gezer, `ffprobe` ile çözünürlük, süre, video kodeği, ses dilleri ve gömülü altyazı dillerini okur, yanındaki `.srt` / `.ass` / `.ssa` / `.vtt` dosyalarına bakar. Eksik bölümleri TMDb'deki yayınlanmış bölümlerle karşılaştırır, aynı filmin veya bölümün birden fazla kopyasını ve altyazısız dosyaları listeler.

Tek bir statik ikili dosyadır: `lumbuz-arsiv`. CGO yoktur; SQLite sürücüsü `modernc.org/sqlite`.

Araç medya klasörlerine **yazmaz**. Dosya silmez, taşımaz, adını değiştirmez. Yazdığı yer kendi SQLite dosyasıdır (ve `report --output` ile istediğiniz rapor dosyası). Bu yollar bir medya kökünün içindeyse komut reddeder.

Bir kök yoksa, boşsa veya beklenen bağlama noktası değilse (BackupPlus takılı değil, rclone inmiş) o köke ait önbellek satırlarına dokunulmaz; dosyalar kayıp sayılmaz. Araç uyarı yazar ve o kök için sıfırdan farklı çıkar.

## Derleme

Go 1.22 veya daha yenisi ve `ffprobe` (ffmpeg paketinden) gerekir. Lumbuz sunucusunda ffmpeg zaten kuruludur.

```bash
cd tools/arsiv
CGO_ENABLED=0 go build -ldflags '-s -w' -o lumbuz-arsiv ./cmd/lumbuz-arsiv
CGO_ENABLED=0 go test ./...
```

`file lumbuz-arsiv` çıktısı `statically linked` olmalıdır.

## Komutlar

```text
lumbuz-arsiv scan     [--config dosya] [--db dosya] [--movies klasör] [--series klasör]
                      [--jobs N] [--probe-timeout saniye] [--retry-errors]
lumbuz-arsiv missing  [--send-to-compass] [--yes] [--force]
lumbuz-arsiv dupes
lumbuz-arsiv nosubs   [--lang tr]
lumbuz-arsiv report   [--json] [--output dosya] [--lang tr]
```

`--movies` ve `--series` tekrarlanabilir. İkisi de verilmezse kökler ayar dosyasından, o da yoksa ortam değişkeninden, o da yoksa Lumbuz'un varsayılan klasörlerinden gelir.

`scan` aynı anda en fazla `--jobs` kadar `ffprobe` çalıştırır. Varsayılan 2'dir; rclone ile bağlanmış Drive'da bu sınır önemlidir. Zaman aşımı varsayılan 30 saniyedir. Önbellek anahtarı dosyanın yolu, boyutu ve değişiklik zamanıdır: değişmeyen dosya yeniden incelenmez. Kalıcı bir `ffprobe` hatası da hatırlanır (`--retry-errors` ile yeniden denenir). Zaman aşımı hatırlanmaz; sonraki taramada tekrar bakılır, çünkü bu çoğu zaman dosyanın değil bağlamanın yavaşlığıdır.

DVD `VTS_N_1.VOB` tek kayıt sayılır, süre parçaların toplamıdır. `VTS_N_2.VOB` ve `VIDEO_TS.VOB` ayrı bölüm sayılmaz. Ekstra klasörler (`extras`, `featurettes`, `özel`, …) ve `-trailer` gibi ekler TMDb bölümünü karşılamaz; numarasız ekstralar 1000'den başlayarak numaralanır, Lumbuz'un `names.py` kuralıyla aynı.

### missing

Yalnızca yayın tarihi bugün veya daha eski olan bölümler eksik sayılır. Tarihi olmayan veya henüz yayınlanmamış bölüm yazılmaz. Fragman, dosya adında `S01E02` geçse bile, bölümü "var" yapmaz.

### dupes

Aynı çözülmüş kimlik (dizi + sezon + bölüm, ya da film adı + yıl) birden fazla dosyadaysa gruptur. `*` daha iyi kopyadır: önce çözünürlük, sonra kodek (av1, hevc, h264), sonra Türkçe altyazı. Bilinen süreler yüzde 3'ten veya 3 saniyeden fazla ayrılıyorsa grup `süreler farklı` diye işaretlenir; yine de listelenir.

### nosubs

Argümansız: hiçbir altyazısı olmayan dosyalar (gömülü veya yan dosya). `--lang tr`: Türkçe altyazısı olmayanlar. `tur`, `turkish`, `türkçe` de Türkçe sayılır. Dili yazılmamış bir `.srt` altyazı sayılır ama Türkçe sayılmaz.

### report

Son taramayı okur, diski yeniden gezmez. `--json` aşağıdaki şemayı yazar. `--lang` verilirse `no_subs` ve `counts.no_subs` o dilin eksikliğini sayar; `no_subs[].missing_lang` hangi süzgecin kullanıldığını söyler. Boşsa süzgeç "hiç altyazı yok"tur.

## Ayar

Sıra: komut bayrağı, ayar dosyası (`--config` veya `LUMBUZ_ARSIV_CONFIG`), ortam değişkeni, varsayılan.

Ortam değişkenleri Lumbuz ile aynıdır. Klasörler `|` ile ayrılır.

| Değişken | Anlamı |
| --- | --- |
| `LUMBUZ_MOVIE_DIRS` / `HOMEFLIX_MOVIE_DIRS` | Film klasörleri |
| `LUMBUZ_SERIES_DIRS` / `HOMEFLIX_SERIES_DIRS` | Dizi klasörleri |
| `LUMBUZ_TMDB_KEY` / `HOMEFLIX_TMDB_KEY` | TMDb anahtarı |
| `LUMBUZ_SECRETS` | `secrets.json` yolu |
| `LUMBUZ_DATA_DIR` | Veritabanı burada `arsiv.db` olur |
| `LUMBUZ_COMPASS_URL` | Compass adresi |
| `LUMBUZ_ARSIV_CONFIG` | Ayar dosyası |

TMDb anahtarı koda yazılmaz. Okuma sırası Lumbuz'unkiyle aynıdır: önce `LUMBUZ_TMDB_KEY` (yoksa `HOMEFLIX_TMDB_KEY`), sonra `secrets.json` içindeki `tmdb_key`. Dosya `--secrets`, `LUMBUZ_SECRETS`, ayardaki `secrets_file`, `./secrets.json`, `/opt/lumbuz/secrets.json` veya `$LUMBUZ_DATA_DIR/secrets.json` konumlarında aranır. Ayar dosyasındaki `tmdb_key` ancak bunların hiçbiri yoksa kullanılır; anahtarı ayar dosyasına koymayın.

Veritabanı yolu: `--db`, ayardaki `db`, `$LUMBUZ_DATA_DIR/arsiv.db`, yoksa `$XDG_DATA_HOME/lumbuz/arsiv.db` veya `~/.local/share/lumbuz/arsiv.db`.

Hiç kök verilmezse adaylar Lumbuz'un `config.py` listesidir, bir de sunucudaki klasörler:

- film: `/media/oguz/BackupPlus/Film`, `/media/oguz/BackupPlus/Movies`, `/srv/lumbuz/Drive/Filmler`, `/srv/lumbuz/Filmler`, `~/Videos/Film`, `~/Videos/Movies`
- dizi: `/media/oguz/BackupPlus/dizi`, `/media/oguz/BackupPlus/Diziler`, `/srv/lumbuz/Drive/Diziler`, `/srv/lumbuz/Diziler`, `~/Videos/dizi`, `~/Videos/Diziler`

Bu varsayılanlardan makinede hiç olmayanlar (önbellekte de izi yoksa) atlanır. Açıkça yazdığınız bir kök yoksa bu bir hatadır. `/srv/lumbuz/Drive` varsa ama bağlama noktası değilse altındaki kökler taranmaz.

Boş bir klasör de taranmaz. rclone düşünce `/srv/lumbuz/Drive` boş bir dizine döner; içindeki her şeyi "silindi" sanmamak için böyledir. Yeni ve gerçekten boş bir kütüphane klasörü de aynı uyarıyı verir: içine bir dosya koyun ya da kökü listeden çıkarın.

Örnek ayar dosyası: `arsiv.example.json`.

```json
{
  "movie_roots": ["/srv/lumbuz/Filmler", "/srv/lumbuz/Drive/Filmler"],
  "series_roots": ["/srv/lumbuz/Diziler", "/srv/lumbuz/Drive/Diziler"],
  "mounts": ["/srv/lumbuz/Drive"],
  "db": "/var/lib/lumbuz/arsiv.db",
  "jobs": 2,
  "probe_timeout_sec": 45,
  "secrets_file": "/opt/lumbuz/secrets.json"
}
```

## Örnek çıktı

`report` (TMDb anahtarı varken):

```text
Arşiv sağlığı
  dosya 1204   film 430   bölüm 770   dizi 18
  eksik bölüm 3   kopya grubu 2   altyazısız 14   inceleme hatası 0
  çözünürlük: 1080p 800, 2160p 20, 720p 360, other 24
  kodek: h264 900, hevc 280, unknown 24

Eksik bölümler
  Dark (2): S03E07, S03E08
  The Bear (1): S02E10

Kopyalar
  Dark S01E01
   * 1080p hevc tr  /srv/lumbuz/Drive/Diziler/Dark/Season 1/Dark.S01E01.mkv
     720p h264   /media/oguz/BackupPlus/dizi/Dark/Dark.S01E01.720p.mkv
  Dune (2021)
   * 2160p hevc tr,en  /srv/lumbuz/Filmler/Dune (2021)/Dune.mkv
     1080p h264 en  /media/oguz/BackupPlus/Film/Dune.2021.1080p.mkv

Altyazı yok
  /srv/lumbuz/Filmler/Eski Kayıt.avi
  …
```

`*` daha iyi kopyadır. `missing` aynı eksik listeyi dizi dizi yazar. `nosubs --lang tr` yalnız Türkçesi olmayan yolları basar.

Drive düşünce:

```text
bağlama noktası değil, önbellek duruyor: /srv/lumbuz/Drive
```

Çıkış kodu 1'dir. Önbellekteki Drive satırları durur.

## Sunucu ve masaüstü

İkisinin diski aynı değildir; araç tek bir yerde her şeyi göremez.

**Sunucu** (`lumbuz-oracle`, Lumbuz-Drive kurulumu). Google Drive salt okunur bağlanır: `lumbuzdrive:Lumbuz` → `/srv/lumbuz/Drive`. Filmler `Filmler`, diziler `Diziler` altındadır. Sunucunun kendi diski `/srv/lumbuz/Filmler` ve `/srv/lumbuz/Diziler`. `ffprobe` kur.sh ile gelir. Tarama ve günlük rapor burada anlamlıdır; zamanlayıcı örneği aşağıdadır. `lumbuz` kullanıcısı bu klasörleri okuyabilir, `/var/lib/lumbuz` altına yazabilir.

**Masaüstü.** BackupPlus burada takılıdır: `/media/oguz/BackupPlus/Film` ve `/media/oguz/BackupPlus/dizi`. Drive'ı sunucu bağlar; `drive-pc.sh` masaüstünde kalıcı bir bağlama açmaz, rclone ayarını sunucuya kopyalar. BackupPlus'ı taramak için aracı masaüstünde, sürücü takılıyken çalıştırın. Compass da masaüstü uygulamasıdır; eksik bölümü kuyruğa koymak için Compass'ın dinlediği adrese buradan erişmek gerekir.

İki makinenin önbelleği ayrıdır. Sunucu raporu Drive'ı ve sunucu diskini, masaüstü raporu BackupPlus'ı görür. İkisini tek raporda birleştiren bir yer yok; bu depodan çıkmıyor.

## systemd zamanlayıcısı

Sunucuda, Drive servisinden sonra, günde bir. Ayar dosyası yalnız sunucudaki kökleri saysın; masaüstünün BackupPlus yolu burada olmasın.

`/etc/systemd/system/lumbuz-arsiv.service`:

```ini
[Unit]
Description=Lumbuz arşiv taraması
After=network-online.target lumbuz-drive.service
Wants=network-online.target

[Service]
Type=oneshot
User=lumbuz
EnvironmentFile=/etc/lumbuz/lumbuz.env
ExecStart=/usr/local/bin/lumbuz-arsiv scan --config /etc/lumbuz/arsiv.json
ExecStart=/usr/local/bin/lumbuz-arsiv report --config /etc/lumbuz/arsiv.json --json --output /var/lib/lumbuz/arsiv-report.json
```

`/etc/systemd/system/lumbuz-arsiv.timer`:

```ini
[Unit]
Description=Lumbuz arşiv taraması, günde bir

[Timer]
OnCalendar=daily
Persistent=true
RandomizedDelaySec=30min

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl enable --now lumbuz-arsiv.timer
```

Drive bağlı değilse `scan` 1 ile çıkar, zamanlayıcı başarısız görünür. Önbellek silinmez. `LUMBUZ_TMDB_KEY` zaten `/etc/lumbuz/lumbuz.env` içindedir; anahtarı birime ayrıca yazmayın.

Masaüstünde zamanlayıcı yerine, sürücü takılıyken elle:

```bash
lumbuz-arsiv scan --movies /media/oguz/BackupPlus/Film --series /media/oguz/BackupPlus/dizi
lumbuz-arsiv report
```

## Compass

`missing --send-to-compass` eksik bölümleri Compass'a koyar. Varsayılan **denemedir**: ne aranacağını ve `POST /api/downloads` gövdesini yazar, istek atmaz, kayıt düşmez. Gerçek gönderim `--yes` iledir. Aynı bölüm SQLite'daki `compass_sent` tablosuna yazılır ve bir daha gönderilmez; `--force` bunu atlar.

Compass'ın kendi araması kullanılır. Jackett'a ayrıca bağlanılmaz. Compass ayarında bir Torznab/Jackett kaynağı varsa `GET /api/search?category=tv` onun sonuçlarını döner (magnet veya `torrentUrl` ile). Kaynak yoksa Compass yalnız Internet Archive'ı arar; güncel dizi bölümü orada yoktur ve araç `bulunamadı` der.

Bu, Lumbuz'un `homeflix/tracker.py` içindeki dizi takibiyle aynı API'dir:

1. `GET /` sayfasındaki `<meta name="app-token" content="…">` okunur.
2. İstekler `x-app-token` başlığıyla gider. 403 olursa anahtar bir kez yenilenir.
3. `GET /api/search?q=…&category=tv`
4. `POST /api/downloads` gövdesi `title`, `source`, `magnet` ve/veya `torrentUrl`, varsa `year`. Seçim Lumbuz'un takip kodundakiyle aynıdır: en az bir seeder, CAM/telesync değil, dizi adı bölüm etiketinden önce durur, 1080p ve WEB-DL/BluRay yeğlenir.
5. Bir sezonda en az üç bölüm eksikse önce `Dizi S02` diye sezon paketi aranır. Paket yoksa bölüm bölüm gidilir.

Adres `LUMBUZ_COMPASS_URL`, `--compass-url` veya ayardaki `compass_url`. Hiçbiri yoksa Lumbuz'un takip kodundaki varsayılan kullanılır: `http://127.0.0.1:8085`.

Bilinmesi gereken sınırlar, Compass'ın kendi kodundan:

- Sunucu `127.0.0.1` üzerinde dinler. `compass.lumbuz.stream` Compass deposunda geçmez; bu araç o ada kendiliğinden bağlanmaz.
- Masaüstü uygulaması portu `0` verir, yani işletim sistemi her açılışta bir port seçer. Depoda bu portu sabitleyen veya bir dosyaya yazan bir yer yok. `8085` yalnız Lumbuz'un varsayılanıdır. Çalışan Compass'ın adresi buysa `LUMBUZ_COMPASS_URL` ile verin; değilse gönderim o adreste başarısız olur.
- Magnet'te birden fazla dosya varsa Compass indirmeyi başlatmaz, durumu `picking` olur ve dosyayı uygulamada seçmek gerekir. Tek dosyalık sonuç hemen başlar. Araç, Compass'ın yazmadığı bir dosya seçme çağrısı uydurmaz. Sezon paketleri çoğu zaman çok dosyalıdır; kuyruğa girer, indirme Compass'ta seçilene kadar durur.

Örnek:

```bash
lumbuz-arsiv missing --send-to-compass
lumbuz-arsiv missing --send-to-compass --yes
```

Deneme satırı şöyledir:

```text
[deneme] Dark S03E07
  arama: Dark S03E07
  seçilen: Dark.S03E07.1080p.WEB-DL
  POST /api/downloads {"title":"Dark.S03E07.1080p.WEB-DL","source":"Jackett","magnet":"magnet:?xt=urn:btih:…"}
```

## JSON şeması

`schema` alanı `lumbuz.arsiv.report.v1` oldukça aşağıdaki adlar ve tipler değişmez. Yeni alan eklenebilir. Boş listeler `null` değil `[]` olur. Tarih `YYYY-MM-DD`, `generated_at` RFC3339 UTC'dir.

```json
{
  "schema": "lumbuz.arsiv.report.v1",
  "generated_at": "2026-12-15T12:00:00Z",
  "counts": {
    "files": 1204,
    "movies": 430,
    "episodes": 770,
    "series": 18,
    "missing_episodes": 3,
    "duplicate_groups": 2,
    "duplicate_files": 4,
    "no_subs": 14,
    "probe_errors": 0
  },
  "breakdown": {
    "resolution": {"2160p": 20, "1080p": 800, "720p": 360, "480p": 0, "other": 24, "unknown": 0},
    "video_codec": {"h264": 900, "hevc": 280}
  },
  "missing": [
    {"series": "Dark", "series_key": "dark", "tmdb_id": 70523, "names": ["Dark"], "season": 3, "episode": 7, "name": "The White Devil", "air_date": "2020-06-27"}
  ],
  "missing_by_series": [
    {"series": "Dark", "tmdb_id": 70523, "count": 2, "episodes": ["S03E07", "S03E08"]}
  ],
  "duplicates": [
    {
      "kind": "episode",
      "series": "Dark",
      "season": 1,
      "episode": 1,
      "title": "Dark",
      "year": "2017",
      "duration_similar": true,
      "copies": [
        {"path": "/srv/lumbuz/Drive/Diziler/Dark/Season 1/Dark.S01E01.mkv", "size": 1400000000, "duration_sec": 3120, "width": 1920, "height": 1080, "resolution": "1080p", "video_codec": "hevc", "audio_langs": ["de"], "sub_langs": ["tr", "en"], "score": 2112, "best": true}
      ]
    }
  ],
  "no_subs": [
    {"path": "/srv/lumbuz/Filmler/Eski Kayıt.avi", "kind": "movie", "title": "Eski Kayıt", "year": "1998", "sub_langs": [], "missing_lang": ""}
  ],
  "unresolved_series": [
    {"series": "Ev Videosu", "reason": "TMDb eşleşmesi yok"}
  ],
  "warnings": []
}
```

`kind` `movie` veya `episode`. `resolution` `2160p`, `1080p`, `720p`, `480p`, `other`, `unknown`. `best: true` gruptaki daha iyi kopyadır. `missing_lang` boşsa dosyada hiç altyazı yoktur; `tr` ise Türkçe yoktur (başka dil olabilir). `unresolved_series`, TMDb'de karşılığı bulunamayan yerel dizilerdir; onlar için uydurma eksik liste üretilmez.

İleride Lumbuz'daki "Arşiv sağlığı" sekmesi bu dosyayı okuyabilir (`/var/lib/lumbuz/arsiv-report.json`).
