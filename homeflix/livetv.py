"""Live TV tab: free channels that broadcasters stream on their own sites, played by each device directly.

Only streams served from the broadcaster's own servers (or the CDN its own website uses) are listed; restreams of
paid channels are left out on purpose. The server never carries video. It keeps the channel logos (so the list looks
right without internet), and every few hours it downloads each channel's small playlist file to see whether the
channel is on air, so dead channels drop out of the list by themselves."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import quote, urljoin, urlsplit

import requests

from .config import IMAGES_DIR, USER_AGENT

# Category ids and the names shown on the chips, in chip order.
CATEGORIES = [('ulusal', 'Ulusal'), ('haber', 'Haber'), ('spor', 'Spor'), ('eglence', 'Eğlence'), ('belgesel', 'Belgesel'),
              ('cocuk', 'Çocuk'), ('muzik', 'Müzik'), ('dunya', 'Dünya')]

# id (iptv-org channel id, used for the logo), name, category, quality label, stream URLs (first that works wins),
# extra flags. 'tr' marks channels that only open from inside Turkey. 'yt' streams are YouTube channel ids played
# in YouTube's own embed (the channel's official 24/7 live stream, or its own uploads where it has none).
CHANNELS = [
    ('TRT1.tr', 'TRT 1', 'ulusal', '1440p', ['https://tv-trt1.medya.trt.com.tr/master.m3u8'], 'tr'),
    ('KanalD.tr', 'Kanal D', 'ulusal', '1080p', ['https://demiroren.daioncdn.net/kanald/kanald.m3u8?app=kanald_web&ce=3']),
    ('ATV.tr', 'ATV', 'ulusal', '1080p', ['https://rnttwmjcin.turknet.ercdn.net/lcpmvefbyo/atv/atv.m3u8',
                                      'https://rnttwmjcin.turknet.ercdn.net/lcpmvefbyo/atv/atv_720p.m3u8']),
    ('StarTV.tr', 'Star TV', 'ulusal', '720p', ['https://dogus.daioncdn.net/startv/startv_720p.m3u8?app=a20ac41e-bdc3-4aa1-934d-26b484480ac9&ce=3']),
    ('TV8.tr', 'TV8', 'ulusal', '1080p', ['https://tv8.daioncdn.net/tv8/tv8.m3u8?app=7ddc255a-ef47-4e81-ab14-c0e5f2949788&ce=3',
                                         'https://tv8-live.daioncdn.net/tv8/tv8.m3u8'], 'tr'),
    ('NOWTV.tr', 'NOW', 'ulusal', '720p', ['https://uycyyuuzyh.turknet.ercdn.net/nphindgytw/nowtv/nowtv.m3u8',
                                       'https://uycyyuuzyh.turknet.ercdn.net/nphindgytw/nowtv/nowtv_720p.m3u8'], 'tr'),
    ('Kanal7.tr', 'Kanal 7', 'ulusal', '1080p', ['https://kanal7-live.daioncdn.net/kanal7/kanal7.m3u8']),
    ('A2TV.tr', 'a2', 'ulusal', '1080p', ['https://rnttwmjcin.turknet.ercdn.net/lcpmvefbyo/a2tv/a2tv.m3u8']),
    ('TRTTurk.tr', 'TRT Türk', 'ulusal', '720p', ['https://tv-trtturk.medya.trt.com.tr/master.m3u8']),
    ('TRT2.tr', 'TRT 2', 'ulusal', '1440p', ['https://tv-trt2.medya.trt.com.tr/master.m3u8'], 'tr'),
    ('ShowTV.tr', 'Show TV', 'ulusal', '1080p', ['https://rmtftbjlne.turknet.ercdn.net/bpeytmnqyp/showtv/showtv_1080p.m3u8',
                                              'https://rmtftbjlne.turknet.ercdn.net/bpeytmnqyp/showtv/showtv.m3u8',
                                              'https://ciner.daioncdn.net/showtv/showtv.m3u8?app=4bc856ef-4c68-4a94-bc87-37dfaaa66558']),
    ('TLC.tr', 'TLC', 'belgesel', '720p', ['https://dogus.daioncdn.net/tlc/tlc.m3u8?app=1aca0aa1-06e3-41ff-a8e5-38d7df475469'], 'tr'),
    ('TV85.tr', 'TV8,5', 'ulusal', '1080p', ['https://tv8.daioncdn.net/tv8bucuk/tv8bucuk.m3u8?app=tv8bucuk_web&ce=3'], 'tr'),
    ('TV4.tr', 'TV4', 'ulusal', '1080p', ['https://tv4-live.lg.mncdn.com/tv4_turkmedya/live.m3u8']),
    ('BiKanal.tr', 'Bi Kanal', 'ulusal', '1080p', ['https://bikanal-live.ercdn.net/bikanal/bikanal.m3u8']),
    ('360.tr', '360', 'ulusal', '1080p', ['https://360tv-live.lg.mncdn.com/tv360_turkmedya/live.m3u8']),
    ('KozaTV.tr', 'Koza TV', 'ulusal', 'HD', ['yt:UC4Ohyy56H4EZAy0Pagsv3iA#Upe7kEomEO0']),
    ('TRTGenc.tr', 'TRT Genç', 'ulusal', '1440p', ['https://tv-trtgenc.medya.trt.com.tr/master.m3u8'], 'tr'),
    ('DMAX.tr', 'DMAX', 'belgesel', '720p', ['https://dogus.daioncdn.net/dmax/dmax.m3u8?app=5a02c599-d17e-4982-9b04-090934d51af7'], 'tr'),

    ('TRTHaber.tr', 'TRT Haber', 'haber', '720p', ['https://tv-trthaber.medya.trt.com.tr/master.m3u8']),
    ('NTV.tr', 'NTV', 'haber', 'HD', ['https://dogus.daioncdn.net/ntv/ntv.m3u8?app=ntv_web']),
    ('AHaber.tr', 'A Haber', 'haber', '1080p', ['https://rnttwmjcin.turknet.ercdn.net/lcpmvefbyo/ahaber/ahaber.m3u8']),
    ('HalkTV.tr', 'Halk TV', 'haber', '1080p', ['https://halktv-live.daioncdn.net/halktv/halktv.m3u8']),
    ('Tele1.tr', 'Tele 1', 'haber', '1080p', ['https://tele1-live.ercdn.net/tele1/tele1.m3u8',
                                              'yt:UCoHnRpOS5rL62jTmSDO5Npw']),
    ('HaberturkTV.tr', 'Habertürk', 'haber', '1080p', ['https://ciner.daioncdn.net/haberturktv/haberturktv.m3u8?app=c98ab0b0-50cc-495b-bb37-778e91f5ff5b&ce=3']),
    ('HaberGlobal.tr', 'Haber Global', 'haber', 'HD', ['yt:UCtc-a9ZUIg0_5HpsPxEO7Qg#EqoCJ8BPxtE']),
    ('24TV.tr', 'TV24', 'haber', '1080p', ['https://kanal24-live.lg.mncdn.com/kanal24_turkmedya/live.m3u8', 'yt:UCN7VYCsI4Lx1-J4_BtjoWUA']),
    ('BloombergHT.tr', 'Bloomberg HT', 'haber', '720p', ['https://ciner.daioncdn.net/bloomberght/bloomberght.m3u8?app=201b9556-b11c-4d92-b264-f21fd24e9aaf&ce=3']),
    ('CNBCe.tr', 'CNBC-e', 'haber', 'HD', ['https://hnpsechtsc.turknet.ercdn.net/xpnvudnlsv/cnbc-e/cnbc-e.m3u8']),
    ('TBMMTV.tr', 'TBMM TV', 'haber', '720p', ['https://meclistv-live.ercdn.net/meclistv/meclistv.m3u8']),

    ('TRTSpor.tr', 'TRT Spor', 'spor', 'HD', ['https://trt.daioncdn.net/trtspor/master.m3u8?app=web',
                                              'https://tv-trtspor1.medya.trt.com.tr/master.m3u8'], 'tr'),
    ('TRTSporYildiz.tr', 'TRT Spor Yıldız', 'spor', '1440p', ['https://trt.daioncdn.net/trtspor-yildiz/master.m3u8?app=web&platform=trtspor'], 'tr'),
    ('ASpor.tr', 'A Spor', 'spor', '1080p', ['https://rnttwmjcin.turknet.ercdn.net/lcpmvefbyo/aspor/aspor.m3u8']),
    ('HTSporTV.tr', 'HT Spor', 'spor', '1080p', ['https://ciner.daioncdn.net/ht-spor/ht-spor.m3u8?app=web']),
    ('SuperLigOzet.tr', 'Süper Lig Özetler (BJK·GS·FB·TS)', 'spor', 'HD', ['yt:UCPe9vNjHF1kEExT5kHwc7aw#superlig']),
    ('FIFAPlus.uk', 'FIFA+', 'spor', '720p', ['https://a62dad94.wurl.com/master/f36d25e7e52f1ba8d7e56eb859c636563214f541/UmFrdXRlblRWLWV1X0ZJRkFQbHVzRW5nbGlzaF9ITFM/playlist.m3u8']),

    ('RedBullTV.at', 'Red Bull TV', 'spor', '1080p', ['https://shls-live-enc.edgenextcdn.net/out/v1/ad35123d4ad041068bce26ae67ee3180/index.m3u8']),
    # Live during events and marathons; otherwise their newest video plays.
    ('Olympics.ch', 'Olympics', 'spor', 'HD', ['yt:UCTl3QQTvqHFjurroKxexy2Q']),
    ('WWE.us', 'WWE', 'spor', 'HD', ['yt:UCJ5v_MCY6GNUBTO8-D3XoAg']),
    ('UFC.us', 'UFC', 'spor', 'HD', ['yt:UCvgfXK4nTYKudb0rFR6noLA']),

    ('BeastGames.us', 'Beast Games', 'eglence', 'HD', ['yt:UC4-79UOlP48-QNGgCko5p2g#uploads']),
    ('TheVoice.us', 'The Voice', 'eglence', 'HD', ['yt:UCpdK1NLHxEUGXc1gq2NxkTw#uploads']),
    ('AmericasGotTalent.us', "America's Got Talent", 'eglence', 'HD', ['yt:UCT2X19JJaJGUN7mrYuImANQ#uploads']),
    ('YetenekSizsiniz.tr', 'Yetenek Sizsiniz Türkiye', 'eglence', 'HD', ['yt:UCoHeCV5EjtRQ80U1u1w6ZRQ']),
    ('GuldurGuldur.tr', 'Güldür Güldür Show', 'eglence', 'HD', ['yt:UCdlEXiVLTEvA280oyMvr8Kw']),

    ('TRTBelgesel.tr', 'TRT Belgesel', 'belgesel', '720p', ['https://tv-trtbelgesel-dai.medya.trt.com.tr/master.m3u8',
                                                            'https://tv-trtbelgesel.medya.trt.com.tr/master.m3u8'], 'tr'),
    ('NASATV.us', 'NASA TV', 'belgesel', 'HD', ['yt:UCLA_DiR1FfKNvjuUpBHmylQ']),
    ('DWDocumentary.de', 'DW Documentary', 'belgesel', 'HD', ['yt:UCW39zufHfsuGgpLviKh297Q#uploads']),
    ('FreeDocumentary.de', 'Free Documentary', 'belgesel', 'HD', ['yt:UCijcd0GR0fkxCAZwkiuWqtQ#uploads']),
    ('NASASpaceflight.us', 'NASASpaceflight', 'belgesel', 'HD', ['yt:UCSUu1lih2RifWkKtDOJdsBA']),
    ('WildEarth.za', 'WildEarth', 'belgesel', 'HD', ['yt:UCV6HJBZD_hZcIX9JVJ3dCXQ']),
    # These run documentary marathons most of the time but not 24/7; when nothing is live, their newest video plays.
    ('NationalGeographic.us', 'Nat Geo', 'belgesel', 'HD', ['yt:UCpVm7bg6pXKo1Pr6k5kxG9A']),
    ('DiscoveryChannel.us', 'Discovery', 'belgesel', 'HD', ['yt:UCqOoboPm3uhY_YXhvhmL-WA']),
    ('ScienceChannel.us', 'Science Channel', 'belgesel', 'HD', ['yt:UCvJiYiBUbw4tmpRSZT2r1Hw']),
    ('RealStories.uk', 'Real Stories', 'belgesel', 'HD', ['yt:UCu4XcDBdnZkV6-5z2f16M0g']),
    ('NHKWorldJapan.jp', 'NHK World', 'belgesel', '1080p', ['https://masterpl.hls.nhkworld.jp/hls/w/live/smarttv.m3u8',
                                                             'https://media-tyo.hls.nhkworld.jp/hls/w/live/master.m3u8']),

    ('TRTCocuk.tr', 'TRT Çocuk', 'cocuk', '1440p', ['https://tv-trtcocuk.medya.trt.com.tr/master.m3u8?app=web',
                                                    'https://tv-trtcocuk.medya.trt.com.tr/master_720.m3u8',
                                                    'https://tv-trtcocuk.medya.trt.com.tr/master.m3u8']),
    ('MinikaCocuk.tr', 'Minika Çocuk', 'cocuk', '720p', ['https://rnttwmjcin.turknet.ercdn.net/lcpmvefbyo/minikago_cocuk/minikago_cocuk.m3u8']),
    ('MinikaGo.tr', 'Minika Go', 'cocuk', '720p', ['https://rnttwmjcin.turknet.ercdn.net/lcpmvefbyo/minikago/minikago.m3u8']),

    ('PeppaPig.uk', 'Peppa Pig', 'cocuk', 'HD', ['yt:UCAOtE1V7Ots4DjM8JLlrYgg']),
    ('BabyBus.cn', 'BabyBus', 'cocuk', 'HD', ['yt:UCpYye8D5fFMUPf9nSfgd4bA']),
    ('SuperSimpleSongs.ca', 'Super Simple Songs', 'cocuk', 'HD', ['yt:UCLsooMJoIpl_7ux2jvdPB-Q']),
    ('Pinkfong.kr', 'Pinkfong Baby Shark', 'cocuk', 'HD', ['yt:UCcdwLMPsaU2ezNSJU1nFoBQ']),
    ('PJMasks.fr', 'PJ Masks', 'cocuk', 'HD', ['yt:UCY2jUnU118sVkdj2xafiJ0g']),
    ('MrBean.uk', 'Mr. Bean', 'cocuk', 'HD', ['yt:UCkAGrHCLFmlK3H2kd6isipg']),
    ('SesameStreet.us', 'Sesame Street', 'cocuk', 'HD', ['yt:UCoookXUzPciGrEZEXmh4Jjg']),
    ('Oddbods.sg', 'Oddbods', 'cocuk', 'HD', ['yt:UCtlth0w7_mYqpHPViMhQ99Q']),
    ('WBKids.us', 'WB Kids (Tom & Jerry, Looney Tunes)', 'cocuk', 'HD', ['yt:UC9trsD1jCTXXtN3xIOIU8gg']),

    ('TRTMuzik.tr', 'TRT Müzik', 'muzik', '720p', ['https://tv-trtmuzik.medya.trt.com.tr/master.m3u8']),
    ('PowerTurkTV.tr', 'Power Türk', 'muzik', '1080p', ['https://livetv.powerapp.com.tr/powerturkTV/powerturkhd.smil/playlist.m3u8']),
    ('PowerTV.tr', 'Power TV', 'muzik', '1080p', ['https://livetv.powerapp.com.tr/powerTV/powerhd.smil/playlist.m3u8']),
    ('PowerTurkTaptaze.tr', 'Power Türk Taptaze', 'muzik', '1080p', ['https://listen.powerapp.com.tr/pturktaptaze/taptaze.smil/playlist.m3u8']),
    ('PowerTurkSlow.tr', 'Power Türk Slow', 'muzik', '1080p', ['https://listen.powerapp.com.tr/pturkslow/slow.smil/playlist.m3u8']),
    ('PowerTurkAkustik.tr', 'Power Türk Akustik', 'muzik', '1080p', ['https://listen.powerapp.com.tr/pturkakustik/akustik.smil/playlist.m3u8']),
    ('PowerLove.tr', 'Power Love', 'muzik', '1080p', ['https://listen.powerapp.com.tr/plove/love.smil/playlist.m3u8']),
    ('PowerDance.tr', 'Power Dance', 'muzik', '1080p', ['https://listen.powerapp.com.tr/dance/dance.smil/playlist.m3u8']),
    ('PowerPlus.tr', 'Power Plus', 'muzik', '1080p', ['https://listen.powerapp.com.tr/pplus/plus.smil/playlist.m3u8']),
    ('PowerPop.tr', 'Power Pop', 'muzik', '1080p', ['https://listen.powerapp.com.tr/ppop/pop.smil/playlist.m3u8']),
    ('Number1TV.tr', 'Number1', 'muzik', 'HD', ['https://b01c02nl.mediatriple.net/videoonlylive/mtkgeuihrlfwlive/broadcast_5c9e17cd59e8b.smil/playlist.m3u8']),
    ('Number1Turk.tr', 'Number1 Türk', 'muzik', 'HD', ['https://b01c02nl.mediatriple.net/videoonlylive/mtkgeuihrlfwlive/broadcast_5c9e187770143.smil/playlist.m3u8']),
    ('Number1Ask.tr', 'Number1 Aşk', 'muzik', '720p', ['https://b01c02nl.mediatriple.net/videoonlylive/mtkgeuihrlfwlive/u_stream_5c9e18f9cea15_1/playlist.m3u8',
                                                       'https://b01c02nl.mediatriple.net/videoonlylive/mtkgeuihrlfwlive/broadcast_5c9e18f9c54e6.smil/playlist.m3u8']),
    ('Number1Dance.tr', 'Number1 Dance', 'muzik', '720p', ['https://b01c02nl.mediatriple.net/videoonlylive/mtkgeuihrlfwlive/u_stream_5c9e2aa8acf44_1/playlist.m3u8',
                                                          'https://b01c02nl.mediatriple.net/videoonlylive/mtkgeuihrlfwlive/broadcast_5c9e2aa89e721.smil/playlist.m3u8']),
    ('Number1Rap.tr', 'Number1 Rap', 'muzik', '720p', ['https://b01c02nl.mediatriple.net/videoonlylive/mtkgeuihrlfwlive/u_stream_5c9e198784bdc_1/playlist.m3u8',
                                                      'https://b01c02nl.mediatriple.net/videoonlylive/mtkgeuihrlfwlive/broadcast_5c9e19877b340.smil/playlist.m3u8']),
    ('DreamTurk.tr', 'Dream Türk', 'muzik', '720p', ['https://live.duhnet.tv/S2/HLS_LIVE/dreamturknp/playlist.m3u8']),

    ('LofiGirl.fr', 'Lofi Girl', 'muzik', 'HD', ['yt:UCSJ4gkVC6NrvII8umztf0Ow']),
    ('ChillhopMusic.nl', 'Chillhop Radio', 'muzik', 'HD', ['yt:UCOxqgCwgOqC2lMqC5PYz_Dg']),
    ('SpinninRecords.nl', "Spinnin' Records Radio", 'muzik', 'HD', ['yt:UCpDJl2EmP7Oh90Vylx0dZtA']),
    ('MonstercatSilk.ca', 'Monstercat Silk', 'muzik', 'HD', ['yt:UCX4sShAQf01LYjYQhG2ZgKg']),
    ('CafeMusicBGM.jp', 'Cafe Music BGM (Jazz)', 'muzik', 'HD', ['yt:UCJhjE7wbdYAae1G25m0tHAA']),
    ('ChillYourMind.de', 'ChillYourMind Radio', 'muzik', 'HD', ['yt:UCmDM6zuSTROOnZnjlt2RJGQ']),
    ('HospitalRecords.uk', 'Hospital Records (DnB)', 'muzik', 'HD', ['yt:UCw49uOTAJjGUdoAeUcp7tOg']),

    ('SkyNews.uk', 'Sky News', 'dunya', 'HD', ['yt:UCoMdktPbSTixAyNGwb-UYkQ']),
    ('ABCNewsLive.us', 'ABC News Live', 'dunya', 'HD', ['yt:UCBi2mrWuNuyYy4gbM6fU18Q']),
    ('NBCNewsNOW.us', 'NBC News NOW', 'dunya', 'HD', ['yt:UCeY0bbntWzzVIaj2z3QigXg']),
    ('CBSNews247.us', 'CBS News 24/7', 'dunya', 'HD', ['yt:UC8p1vwvWtl6T73JiExfWs1g']),
    ('Africanews.cg', 'Africanews', 'dunya', 'HD', ['yt:UC1_E8NeF5QHY2dtdLRBCCLA']),
    ('DWEspanol.de', 'DW Español', 'dunya', 'HD', ['yt:UCT4Jg8h03dD0iN3Pb5L0PMA']),
    ('TRTWorld.tr', 'TRT World', 'dunya', '1080p', ['https://tv-trtworld.medya.trt.com.tr/master.m3u8']),
    ('DW.de', 'DW English', 'dunya', '1080p', ['https://dwamdstream102.akamaized.net/hls/live/2015525/dwstream102/master.m3u8']),
    ('France24.fr', 'France 24', 'dunya', '1080p', ['https://live.france24.com/hls/live/2037218-b/F24_EN_HI_HLS/master_5000.m3u8',
                                                    'https://live.france24.com/hls/live/2037218/F24_EN_HI_HLS/master_5000.m3u8']),
    ('AlJazeera.qa', 'Al Jazeera English', 'dunya', '1080p', ['https://live-hls-apps-aje-fa.getaj.net/AJE/index.m3u8']),
    ('EuronewsEnglish.fr', 'Euronews', 'dunya', '720p', ['https://cdn-euronews.akamaized.net/live/eds/euronews-en/25002/index.m3u8']),
    ('BloombergTV.us', 'Bloomberg', 'dunya', '720p', ['https://bloomberg.com/media-manifest/streams/eu.m3u8']),
    ('DasErste.de', 'Das Erste', 'dunya', '1080p', ['https://daserste-live.ard-mcdn.de/daserste/live/hls/int/master.m3u8']),
]

CHECK_EVERY = 6 * 3600
# Some broadcaster CDNs (ATV's) take up to ~10 s to answer, so a shorter limit hides working channels.
CHECK_TIMEOUT = 20
# A channel is hidden only after this many failed checks in a row, so one hiccup doesn't make it disappear.
DEAD_AFTER = 2
LOGO_LIST = 'https://iptv-org.github.io/api/logos.json'
# Logos for channels iptv-org doesn't list (YouTube-only channels): their YouTube channel pictures.
LOGO_URLS = {
    'DWDocumentary.de': 'https://yt3.googleusercontent.com/rgphL4c6DGPlwzkxIzE5tH0DPe1yuynH0nTdOAecCVIX5gUjJGsCwXtp9wnxjcsfqboL6C5aFg=s240-c-k-c0x00ffffff-no-rj',
    'FreeDocumentary.de': 'https://yt3.googleusercontent.com/xKTkbX06Be5s6Kt6Ff28SIvDp4zyhJcZEJzmqjM12eKAfUEsSz-wvMhR0rx0Q7bc2dxFdiT4PA=s240-c-k-c0x00ffffff-no-rj',
}
LOGO_DIR = os.path.join(IMAGES_DIR, 'live')
LOGO_MAX_AGE = 7 * 86400
LOGO_EXT = ('png', 'svg', 'jpg', 'webp')
os.makedirs(LOGO_DIR, exist_ok=True)
LIVETV_PROXY = os.environ.get('LUMBUZ_LIVETV_PROXY', '').strip()

_http = requests.Session()
_http.headers['User-Agent'] = USER_AGENT


def _proxies_for(url):
    if not LIVETV_PROXY or not url or url.startswith('yt:'):
        return None
    h = urlsplit(url).hostname or ''
    if any(d in h for d in ('medya.trt.com.tr', 'daioncdn.net', 'ercdn.net', 'lg.mncdn.com')):
        return {'http': LIVETV_PROXY, 'https': LIVETV_PROXY}
    return None
_lock = threading.Lock()
# id -> {'ok': True/False/None, 'fails': n, 'url': working URL, 'cors': True/False/None, 'at': time}
_status = {}


def _channel(row):
    cid, name, cat, quality, urls = row[:5]
    flags = row[5] if len(row) > 5 else ''
    return {'id': cid, 'name': name, 'cat': cat, 'q': quality, 'urls': urls, 'tr': 'tr' in flags}


def channels():
    """The channel list for the web app, dead channels left out. A channel not checked yet is listed."""
    out = []
    with _lock:
        status = dict(_status)
    for i, row in enumerate(CHANNELS):
        ch = _channel(row)
        st = status.get(ch['id'], {})
        if st.get('ok') is False and st.get('fails', 0) >= DEAD_AFTER:
            continue
        url = st.get('url') or ch['urls'][0]
        item = {'id': ch['id'], 'n': ch['name'], 'cat': ch['cat'], 'q': ch['q'], 'no': i + 1,
                'logo': f"/img/live/{ch['id']}" if logo_file(ch['id']) else '', 'ok': st.get('ok')}
        if url.startswith('yt:'):
            # 'yt:<channel id>' plays the channel's current live video; 'yt:<channel id>#<video id>' a fixed one
            # (a channel whose /live page shows a programme instead of its 24/7 feed).
            # 'yt:<channel id>#uploads' plays the channel's videos one after another, newest first (a channel that
            # has no 24/7 live stream, like DW Documentary).
            chan, _, fixed = url[3:].partition('#')
            item['yt'] = chan
            if fixed == 'superlig':
                key = f'{chan}#superlig'
                hit = _ytu.get(key)
                if hit:
                    vids, pl_id = hit[1], hit[2]
                else:
                    vids, pl_id = youtube_superlig_highlights(chan)
                item['ytl'] = pl_id or SUPERLIG_FALLBACK_PLAYLIST
                if vids:
                    item['ytv'], item['ytp'] = vids[0], ','.join(vids[1:])
            elif fixed == 'uploads':
                item['ytl'] = 'UU' + chan[2:]
                # Already published videos only: the uploads playlist starts with announced premieres, which
                # YouTube's player shows as "Video unavailable".
                vids = _ytu.get(chan, (0, []))[1]
                if vids:
                    item['ytv'], item['ytp'] = vids[0], ','.join(vids[1:])
            else:
                vid = fixed or _yt.get(chan, (0, None))[1]
                if vid:
                    item['ytv'] = vid
        else:
            item['url'] = url
            item['alt'] = [u for u in ch['urls'] if u != url and not u.startswith('yt:')]
            # False: the broadcaster's playlists have no CORS header, so browsers read them through /api/live/pl.
            item['cors'] = st.get('cors')
        if ch['tr']:
            item['tr'] = 1
        out.append(item)
    return {'channels': out, 'cats': [{'id': k, 'n': n} for k, n in CATEGORIES]}


def find(cid):
    return next((_channel(r) for r in CHANNELS if r[0] == cid), None)


def working_url(cid):
    with _lock:
        st = _status.get(cid)
        if st and st.get('url') and not st['url'].startswith('yt:'):
            return st['url']
    ch = find(cid)
    if not ch:
        return None
    for u in ch.get('urls', []):
        if u and not u.startswith('yt:'):
            return u
    return None


# ---------------------------------------------------------------- on-air check

def _read(url, headers=None, limit=262144):
    """(status, text, response headers, final URL) of a playlist or page; reads at most `limit` bytes."""
    r = _http.get(url, timeout=CHECK_TIMEOUT, headers=headers or {}, proxies=_proxies_for(url), stream=True)
    try:
        body = r.raw.read(limit, decode_content=True).decode('utf-8', 'replace')
    finally:
        r.close()
    return r.status_code, body, r.headers, r.url


def _check_segment(seg_url):
    """Verify the first media segment is actually readable (catches 401/403/503/geoblock)."""
    if not seg_url or 'geoblock' in seg_url.lower():
        return False
    try:
        r = _http.get(seg_url, timeout=8, proxies=_proxies_for(seg_url), stream=True)
        try:
            ok = r.status_code == 200 and len(r.raw.read(1024)) > 0
        finally:
            r.close()
        return ok
    except (requests.RequestException, OSError):
        return False


def _check_url(url):
    """(on air, CORS allowed) for one stream. Verifies playlist AND first media segment so geo-blocked/401/503
    streams drop cleanly instead of appearing playable."""
    if url.startswith('yt:'):
        if url.endswith('#superlig'):
            youtube_superlig_highlights(url[3:].partition('#')[0])
            return True, True
        if url.endswith('#uploads'):
            youtube_uploads(url[3:].partition('#')[0])
        elif '#' not in url:
            youtube_live(url[3:])  # when the lookup fails, the app falls back to YouTube's by-channel embed
        return True, None
    try:
        status, body, headers, final = _read(url, {'Origin': 'http://homeflix.local'})
        if status != 200 or '#EXTM3U' not in body[:1024] or 'geoblock' in final.lower():
            return False, None
        cors = headers.get('Access-Control-Allow-Origin') in ('*', 'http://homeflix.local')
        variants = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.startswith('#')]
        if '#EXT-X-STREAM-INF' not in body or not variants:
            if variants and not _check_segment(urljoin(final, variants[-1])):
                return False, None
            return True, cors
        # Players drop a quality that doesn't answer and use the next, so the channel is on air while any of its
        # first few qualities answers (ATV's 1080p one is often dead while 720p plays).
        for variant in variants[:3]:
            vurl = urljoin(final, variant)
            if 'geoblock' in vurl.lower():
                continue
            try:
                vstatus, vbody, vheaders, vfinal = _read(vurl, {'Origin': 'http://homeflix.local'})
            except (requests.RequestException, OSError):
                continue
            if vstatus == 200 and '#EXTM3U' in vbody[:1024] and 'geoblock' not in vfinal.lower():
                segs = [ln.strip() for ln in vbody.splitlines() if ln.strip() and not ln.startswith('#')]
                if segs and not _check_segment(urljoin(vfinal, segs[-1])):
                    continue
                return True, cors and vheaders.get('Access-Control-Allow-Origin') in ('*', 'http://homeflix.local')
        return False, None
    except (requests.RequestException, OSError):
        return False, None


# ---------------------------------------------------------------- playlist pass-through

def _base_domain(host):
    return '.'.join(host.split('.')[-2:])


def proxy_allowed(cid, url):
    """Only playlists on the channel's own servers (same domain as its listed URLs) pass through."""
    ch = find(cid)
    host = urlsplit(url).hostname or ''
    if not ch or urlsplit(url).scheme not in ('http', 'https'):
        return False
    return any(_base_domain(urlsplit(u).hostname or '') == _base_domain(host) for u in ch['urls'] if not u.startswith('yt:'))


_URI_ATTR = re.compile(r'URI="([^"]+)"')


def proxy_playlist(cid, url):
    """A channel's playlist text, for browsers that may not read it from the broadcaster (no CORS header). Links to
    other playlists point back here; links to video segments become absolute, so the video itself still goes from
    the broadcaster straight to the device. Returns (status, text)."""
    try:
        status, body, _, final = _read(url)
    except (requests.RequestException, OSError):
        return 502, ''
    if status != 200 or '#EXTM3U' not in body[:1024]:
        return status if status != 200 else 502, ''

    def link(u, playlist):
        absolute = urljoin(final, u.strip())
        return f'/api/live/pl/{cid}?u={quote(absolute, safe="")}' if playlist else absolute

    out, next_is_playlist = [], False
    for ln in body.splitlines():
        if ln.startswith('#'):
            if ln.startswith('#EXT-X-STREAM-INF'):
                next_is_playlist = True
            is_pl = ln.startswith(('#EXT-X-MEDIA', '#EXT-X-I-FRAME-STREAM-INF'))
            ln = _URI_ATTR.sub(lambda m: f'URI="{link(m.group(1), is_pl or ".m3u8" in m.group(1))}"', ln)
            out.append(ln)
        elif ln.strip():
            out.append(link(ln, next_is_playlist or '.m3u8' in ln.split('?')[0]))
            next_is_playlist = False
        else:
            out.append(ln)
    return 200, '\n'.join(out) + '\n'


# ---------------------------------------------------------------- YouTube live streams

YT_MAX_AGE = 3 * 3600
_yt = {}


_BROWSER_UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
# SOCS answers YouTube's EU cookie question ("reject all"), so servers in Europe get the page instead of consent.youtube.com.
_YT_HEADERS = {'Accept-Language': 'en', 'Cookie': 'CONSENT=YES+1; SOCS=CAI', 'User-Agent': _BROWSER_UA}


def _yt_feed(channel_id):
    """Video ids of the channel's newest uploads and live streams, newest first. The feed opens from data-centre
    servers too, where YouTube's pages ask to sign in ("confirm you're not a bot")."""
    try:
        status, body, _, _ = _read(f'https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}', _YT_HEADERS)
    except (requests.RequestException, OSError):
        return []
    return re.findall(r'<yt:videoId>([\w-]{11})</yt:videoId>', body) if status == 200 else []


_ytu = {}

SUPERLIG_FALLBACK_PLAYLIST = 'PLKJN0lLn9v6c'
_SUPERLIG_TEAMS = ('beşiktaş', 'besiktas', 'galatasaray', 'fenerbahçe', 'fenerbahce', 'trabzonspor')
_SUPERLIG_EXCLUDE = ('basketbol', 'voleybol', 'kadın', 'kadin', 'röportaj', 'açıklama', 'basın', '#shorts', 'shorts', 'fuzul', 'beko', 'opet')


def _ytdlp_bin():
    venv_bin = os.path.join(os.path.dirname(sys.executable), 'yt-dlp')
    if os.path.isfile(venv_bin) and os.access(venv_bin, os.X_OK):
        return venv_bin
    return shutil.which('yt-dlp') or 'yt-dlp'


def _tr_lower(s):
    return (s or '').replace('İ', 'i').replace('I', 'ı').lower()


def _is_superlig_team_match(title, require_highlight_kw=False):
    tl = _tr_lower(title)
    if any(x in tl for x in _SUPERLIG_EXCLUDE):
        return False
    if not any(tm in tl for tm in _SUPERLIG_TEAMS):
        return False
    if require_highlight_kw:
        has_ozet = any(k in tl for k in ('özet', 'ozet', 'highlights'))
        has_lig = any(k in tl for k in ('süper lig', 'super lig', 'maç özeti', 'geniş özet', 'match highlights'))
        return has_ozet and has_lig
    return True


def youtube_superlig_highlights(channel_id='UCPe9vNjHF1kEExT5kHwc7aw'):
    """Newest official Süper Lig match highlights for Beşiktaş, Galatasaray, Fenerbahçe, and Trabzonspor."""
    key = f'{channel_id}#superlig'
    hit = _ytu.get(key)
    if hit and time.time() - hit[0] < YT_MAX_AGE:
        return hit[1], hit[2]

    ytdlp = _ytdlp_bin()
    vids = []
    seen = set()

    def _add(vid):
        if vid and re.fullmatch(r'[\w-]{11}', vid) and vid not in seen:
            seen.add(vid)
            vids.append(vid)

    # Step A: Check channel RSS feed first so very latest matches appear immediately.
    try:
        status, body, _, _ = _read(f'https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}', _YT_HEADERS)
        if status == 200:
            for entry in body.split('<entry>')[1:]:
                vid_m = re.search(r'<yt:videoId>([\w-]{11})</yt:videoId>', entry)
                tit_m = re.search(r'<title>(.*?)</title>', entry, re.S)
                if vid_m and tit_m and _is_superlig_team_match(tit_m.group(1), require_highlight_kw=True):
                    _add(vid_m.group(1))
    except (requests.RequestException, OSError):
        pass

    # Step B: Dynamically locate the latest Trendyol Süper Lig highlights playlist and read newest-first (reversed).
    pl_id = SUPERLIG_FALLBACK_PLAYLIST
    try:
        out = subprocess.check_output(
            [ytdlp, '--flat-playlist', '--dump-single-json', '--playlist-end', '30', '--no-warnings',
             f'https://www.youtube.com/channel/{channel_id}/playlists'],
            stderr=subprocess.DEVNULL, timeout=20,
        )
        data = json.loads(out.decode('utf-8', errors='ignore'))
        for e in (data.get('entries') or []):
            t = _tr_lower(e.get('title') or '')
            if 'süper lig' in t and 'özet' in t and 'shorts' not in t and 'basketbol' not in t and e.get('id'):
                pl_id = e['id']
                break
    except (OSError, ValueError, subprocess.SubprocessError):
        pass

    try:
        out = subprocess.check_output(
            [ytdlp, '--flat-playlist', '--dump-single-json', '--no-warnings',
             f'https://www.youtube.com/playlist?list={pl_id}'],
            stderr=subprocess.DEVNULL, timeout=25,
        )
        data = json.loads(out.decode('utf-8', errors='ignore'))
        for e in reversed(data.get('entries') or []):
            if _is_superlig_team_match(e.get('title') or '', require_highlight_kw=False):
                _add(e.get('id'))
                if len(vids) >= 25:
                    break
    except (OSError, ValueError, subprocess.SubprocessError):
        pass

    if not vids and hit:
        vids, pl_id = hit[1], hit[2]
    _ytu[key] = (time.time(), vids, pl_id)
    return vids, pl_id


def youtube_uploads(channel_id):
    """The channel's newest published videos (up to 15), newest first, from its feed. Premieres that haven't
    started yet have no views, so they are left out."""
    hit = _ytu.get(channel_id)
    if hit and time.time() - hit[0] < YT_MAX_AGE:
        return hit[1]
    vids = []
    try:
        status, body, _, _ = _read(f'https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}', _YT_HEADERS)
        if status == 200:
            for entry in body.split('<entry>')[1:]:
                vid = re.search(r'<yt:videoId>([\w-]{11})</yt:videoId>', entry)
                views = re.search(r'<media:statistics views="(\d+)"', entry)
                if vid and views and int(views.group(1)) > 0:
                    vids.append(vid.group(1))
    except (requests.RequestException, OSError):
        pass
    vids = vids or (hit[1] if hit else [])
    _ytu[channel_id] = (time.time(), vids)
    return vids


def youtube_live(channel_id):
    """The id of a YouTube channel's current live video (embedding the video works on more devices than YouTube's
    by-channel live embed). Looked up at most every YT_MAX_AGE; None when it can't be found. The video id sits
    about 800 KB into YouTube's page, so the whole page is read. Where YouTube shows a bot check instead (the online
    server's data-centre address), the page still names the live video, and the channel's feed confirms which one."""
    hit = _yt.get(channel_id)
    if hit and time.time() - hit[0] < YT_MAX_AGE:
        return hit[1]
    vid = hit[1] if hit else None
    found, body = None, ''
    try:
        status, body, _, _ = _read(f'https://www.youtube.com/channel/{channel_id}/live', _YT_HEADERS, limit=3_000_000)
        m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([\w-]{11})"', body)
        found = m.group(1) if status == 200 and m else None
    except (requests.RequestException, OSError):
        pass
    if not found:
        feed = _yt_feed(channel_id)
        on_page = re.findall(r'"videoId":"([\w-]{11})"', body)
        found = next((v for v in on_page if v in feed), None) or (feed[0] if feed else None)
    vid = found or vid
    _yt[channel_id] = (time.time(), vid)
    return vid


def check_channel(cid):
    ch = find(cid)
    if not ch:
        return None
    result = {'ok': False, 'url': None, 'cors': None}
    for url in ch['urls']:
        ok, cors = _check_url(url)
        if ok:
            result = {'ok': True, 'url': url, 'cors': cors}
            break
    with _lock:
        prev = _status.get(cid, {})
        fails = 0 if result['ok'] else prev.get('fails', 0) + 1
        _status[cid] = {**result, 'fails': fails, 'at': time.time()}
    return _status[cid]


def check_all():
    alive = 0
    for row in CHANNELS:
        st = check_channel(row[0])
        alive += bool(st and st['ok'])
        time.sleep(0.3)
    dead = [r[1] for r in CHANNELS if not _status.get(r[0], {}).get('ok')]
    print(f"Canlı TV: {alive}/{len(CHANNELS)} kanal yayında" + (f" (açılmayan: {', '.join(dead)})" if dead else ''))
    return alive


def report_failure(cid, code, agent):
    """A device couldn't play a channel: logged, and the channel is checked again right away."""
    ch = find(cid)
    if not ch:
        return
    print(f"Canlı TV: {ch['name']} cihazda açılmadı ({code}) · {agent[:80]}")
    threading.Thread(target=check_channel, args=(cid,), daemon=True).start()


# ---------------------------------------------------------------- logos

def logo_file(cid):
    for ext in LOGO_EXT:
        p = os.path.join(LOGO_DIR, f'{cid}.{ext}')
        if os.path.exists(p):
            return p
    return None


def _pick_logo(entries):
    """The best logo for one channel from iptv-org's list: the main feed's, wide and large."""
    def score(e):
        tags = e.get('tags') or []
        return (e.get('feed') is None, 'horizontal' in tags or (e.get('width') or 0) >= (e.get('height') or 0),
                e.get('format') in ('PNG', 'SVG'), (e.get('width') or 0))
    return max(entries, key=score) if entries else None


def _yt_avatar(cid):
    """The YouTube channel picture of a YouTube-only channel iptv-org has no logo for."""
    ch = find(cid)
    yt = next((u[3:].partition('#')[0] for u in ch['urls'] if u.startswith('yt:')), None) if ch else None
    if not yt:
        return None
    try:
        status, body, _, _ = _read(f'https://www.youtube.com/channel/{yt}', _YT_HEADERS, limit=2_000_000)  # the picture sits ~850 KB in
    except (requests.RequestException, OSError):
        return None
    m = re.search(r'<meta property="og:image" content="(https://yt3\.[^"]+)"', body) if status == 200 else None
    return re.sub(r'=s\d+-', '=s240-', m.group(1)) if m else None


def _get_logo(url):
    try:
        r = _http.get(url, timeout=20, headers={'Accept': 'image/png,image/jpeg'})
    except requests.RequestException:
        return None
    return r if r.status_code == 200 and len(r.content) >= 100 else None


def fetch_logos(force=False):
    """Saves every channel's logo on the server (once; refreshed weekly) so devices without internet see them."""
    missing = [r[0] for r in CHANNELS if force or not logo_file(r[0]) or
               time.time() - os.path.getmtime(logo_file(r[0])) > LOGO_MAX_AGE]
    if not missing:
        return 0
    try:
        listing = _http.get(LOGO_LIST, timeout=60).json()
    except (requests.RequestException, ValueError):
        return 0
    by_channel = {}
    for e in listing:
        if e.get('channel') in missing:
            by_channel.setdefault(e['channel'], []).append(e)
    saved = 0
    for cid in missing:
        best = _pick_logo(by_channel.get(cid, []))
        if (not best or not best.get('url')) and cid in LOGO_URLS:
            best = {'url': LOGO_URLS[cid], 'format': ''}
        if not best or not best.get('url'):
            avatar = _yt_avatar(cid)
            best = {'url': avatar, 'format': ''} if avatar else None
        if not best or not best.get('url'):
            continue
        ext = (best.get('format') or '').lower()
        if ext not in LOGO_EXT:
            m = re.search(r'\.(png|svg|jpg|webp)(\?|$)', best['url'], re.I)
            ext = m.group(1).lower() if m else ''
        r = _get_logo(best['url'])
        if r is None and 'yt3.' not in best['url']:
            # iptv-org's image host (imgur) refuses the online server's address, so the YouTube picture is used instead.
            avatar = _yt_avatar(cid)
            r = _get_logo(avatar) if avatar else None
            ext = ''
        if r is None:
            continue
        if not ext:
            kind = r.headers.get('Content-Type', '')
            ext = 'jpg' if 'jpeg' in kind else 'webp' if 'webp' in kind else 'png'
        old = logo_file(cid)
        if old:
            os.remove(old)
        with open(os.path.join(LOGO_DIR, f'{cid}.{ext}'), 'wb') as f:
            f.write(r.content)
        saved += 1
        time.sleep(0.5)
    return saved


def warm_loop():
    """Logos once, then an on-air check of every channel every CHECK_EVERY (a few KB per channel)."""
    time.sleep(40)
    while True:
        try:
            n = fetch_logos()
            if n:
                print(f"Canlı TV: {n} kanal logosu indirildi")
            check_all()
        except Exception as e:
            print(f"Canlı TV kontrol hatası: {e}")
        time.sleep(CHECK_EVERY)


def status_report():
    with _lock:
        status = dict(_status)
    return [{'id': r[0], 'n': r[1], **{k: status.get(r[0], {}).get(k) for k in ('ok', 'cors', 'url', 'fails', 'at')}}
            for r in CHANNELS]


if __name__ == '__main__':
    # python -m homeflix.livetv : checks every channel from this computer and prints the result.
    fetch_logos()
    check_all()
    for s in status_report():
        print(f"{'OK ' if s['ok'] else 'YOK'} cors={s['cors']!s:5} {s['n']}")
