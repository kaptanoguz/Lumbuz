package com.kaptanoguz.homeflix.tv;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.UiModeManager;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.KeyEvent;
import android.view.Gravity;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

public class MainActivity extends Activity {

    private static final String PREFS = "homeflix_tv";
    private static final String KEY_URL = "server_url";
    private static final String KEY_PREF_VERSION = "pref_version";
    private static final int PREF_VERSION = 2;

    private static final String URL_ONLINE = "https://lumbuz.stream";
    private static final String URL_LOCAL_TV = "https://tv.lumbuz.stream";

    private FrameLayout root;
    private WebView web;
    private View customView;
    private WebChromeClient.CustomViewCallback customCallback;
    private WebChromeClient chrome;
    private AlertDialog dialog;
    private String navJs = "";
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable retry = () -> load(currentUrl());
    private TextView offlineView;
    private boolean offline;
    private boolean loadFailed;
    private boolean clearHistoryOnLoad;
    private boolean searching;
    private boolean searchedThisOutage;

    // Ağda sunucu bulma: homeflix/discovery.py ile aynı port ve mesaj.
    private static final int DISCOVERY_PORT = 5099;
    private static final String QUESTION = "HOMEFLIX?";

    // Bulunan her sunucu {adres, bilgisayar adı}; hiç yoksa liste boş.
    private interface Found {
        void on(List<String[]> servers);
    }

    private static final int RETRY_MS = 5000;
    private static final String ADDRESS_HINT = "Sunucu adresini girin (örn. tv.lumbuz.stream veya 10.1.5.74:5000)";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        web = new WebView(this);
        root.addView(web, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));
        offlineView = new TextView(this);
        offlineView.setBackgroundColor(Color.parseColor("#0b0b0f"));
        offlineView.setTextColor(Color.parseColor("#f5f5f7"));
        offlineView.setTextSize(20);
        offlineView.setGravity(Gravity.CENTER);
        offlineView.setPadding(48, 0, 48, 0);
        offlineView.setVisibility(View.GONE);
        // Telefonda kumanda yok: bağlantı ekranına dokunmak sunucu seçim penceresini açar.
        offlineView.setOnClickListener(v -> showServerDialog());
        root.addView(offlineView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);

        navJs = readAsset("tv-nav.js");
        setupWebView();
        // İlk açılışta (ve v1.4 öncesi sürümlerden güncellemede) varsayılan olarak https://lumbuz.stream açılır;
        // kullanıcının sonradan seçtiği adres (ör. https://tv.lumbuz.stream) hatırlanır.
        if (prefs().getInt(KEY_PREF_VERSION, 0) < PREF_VERSION) {
            prefs().edit()
                    .putString(KEY_URL, BuildConfig.DEFAULT_URL)
                    .putInt(KEY_PREF_VERSION, PREF_VERSION)
                    .apply();
        }
        load(currentUrl());
    }

    private boolean isTvDevice() {
        UiModeManager ui = (UiModeManager) getSystemService(UI_MODE_SERVICE);
        if (ui != null && ui.getCurrentModeType() == Configuration.UI_MODE_TYPE_TELEVISION) {
            return true;
        }
        return getPackageManager().hasSystemFeature(PackageManager.FEATURE_LEANBACK);
    }

    private void setupWebView() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setUserAgentString(s.getUserAgentString() + (isTvDevice() ? " HomeflixTV LumbuzTV" : " LumbuzAndroid"));

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(web, true);

        web.setBackgroundColor(Color.BLACK);
        web.setKeepScreenOn(true);
        web.setFocusable(true);
        web.setFocusableInTouchMode(true);
        web.requestFocus();
        web.addJavascriptInterface(new AppBridge(), "LumbuzApp");

        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                // Lumbuz menü ve oynatıcıyı açarken geçmişe kayıt ekler (history.pushState) ve WebView bunu da
                // sayfa yüklendi diye bildirir; bu yüzden burada normalde geçmiş silinmemeli, yoksa X / geri oku çalışmaz.
                // Yalnızca sunucu değiştirildiğinde önceki sunucunun geçmişi temizlenir.
                if (loadFailed) return;
                hideOffline();
                if (clearHistoryOnLoad) {
                    clearHistoryOnLoad = false;
                    view.clearHistory();
                }
                CookieManager.getInstance().flush();
                view.evaluateJavascript(navJs, null);  // tv-nav.js kendini bir kez kurar
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    loadFailed = true;
                    showOffline();
                }
            }
        });

        chrome = new WebChromeClient() {
            @Override
            public void onShowCustomView(View view, CustomViewCallback callback) {
                if (customView != null) {
                    callback.onCustomViewHidden();
                    return;
                }
                customView = view;
                customCallback = callback;
                web.setVisibility(View.GONE);
                root.addView(view, new FrameLayout.LayoutParams(
                        FrameLayout.LayoutParams.MATCH_PARENT,
                        FrameLayout.LayoutParams.MATCH_PARENT));
            }

            @Override
            public void onHideCustomView() {
                if (customView == null) return;
                root.removeView(customView);
                customView = null;
                web.setVisibility(View.VISIBLE);
                web.requestFocus();
                if (customCallback != null) {
                    customCallback.onCustomViewHidden();
                    customCallback = null;
                }
            }

            @Override
            public Bitmap getDefaultVideoPoster() {
                return Bitmap.createBitmap(1, 1, Bitmap.Config.ARGB_8888);
            }
        };
        web.setWebChromeClient(chrome);
    }

    // ---- Sunucu adresi ve web köprüsü ----

    public final class AppBridge {
        @JavascriptInterface
        public String getServerUrl() {
            return currentUrl();
        }

        @JavascriptInterface
        public boolean isTv() {
            return isTvDevice();
        }

        @JavascriptInterface
        public void setServerUrl(String url) {
            handler.post(() -> {
                String u = normalizeUrl(url);
                Toast.makeText(MainActivity.this, "Bağlanılıyor: " + displayHost(u), Toast.LENGTH_SHORT).show();
                useUrl(u);
            });
        }

        @JavascriptInterface
        public void openServerDialog() {
            handler.post(() -> showServerDialog());
        }

        @JavascriptInterface
        public void openAddressDialog() {
            handler.post(() -> showAddressDialog(ADDRESS_HINT));
        }

        @JavascriptInterface
        public void discoverServers() {
            handler.post(() -> startDiscovery());
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    private String currentUrl() {
        return prefs().getString(KEY_URL, BuildConfig.DEFAULT_URL);
    }

    private void load(String url) {
        handler.removeCallbacks(retry);
        loadFailed = false;
        web.loadUrl(url);
    }

    // Sunucuya geçici olarak ulaşılamıyorsa adresi silmek yerine kayıtlı adresi sessizce tekrar dener.
    // Mesaj WebView'in üstünde ayrı bir katmanda durur, tarayıcı geçmişine girmez.
    // Bu ekranda OK / MENU tuşu ya da ekrana dokunmak sunucu seçim penceresini açar.
    private void showOffline() {
        offline = true;
        String host = displayHost(currentUrl());
        offlineView.setText("LUMBUZ\n\n" + host + " adresine bağlanılamıyor.\n"
                + "Bağlantınızı kontrol edin. 5 saniye içinde tekrar denenecek.\n\n"
                + "Sunucu değiştirmek için OK tuşuna basın ya da ekrana dokunun.");
        offlineView.setVisibility(View.VISIBLE);
        handler.removeCallbacks(retry);
        handler.postDelayed(retry, RETRY_MS);
        // Yalnızca yerel http:// adresi kullanılıyorsa (modem yeni IP vermiş olabilir) bir kez ağda aranır.
        if (!searchedThisOutage && currentUrl().startsWith("http://")) {
            searchedThisOutage = true;
            // Ağda birden fazla Lumbuz varsa kendiliğinden geçmez; OK > "Ev ağında otomatik bul" ile seçilir.
            discover(servers -> {
                if (servers.size() != 1 || !offline) return;
                String url = servers.get(0)[0];
                if (!sameUrl(url, currentUrl())) useUrl(url);
            });
        }
    }

    private void showStatus(String text) {
        offline = true;
        offlineView.setText(text);
        offlineView.setVisibility(View.VISIBLE);
    }

    private void useUrl(String url) {
        prefs().edit()
                .putString(KEY_URL, url)
                .putInt(KEY_PREF_VERSION, PREF_VERSION)
                .apply();
        clearHistoryOnLoad = true;
        web.stopLoading();
        load(url);
    }

    private void showServerDialog() {
        if (dialog != null && dialog.isShowing()) return;
        handler.removeCallbacks(retry);
        String cur = currentUrl();
        String[] items = new String[]{
                (sameUrl(cur, URL_ONLINE) ? "✓ " : "") + "lumbuz.stream  (Online · Varsayılan)",
                (sameUrl(cur, URL_LOCAL_TV) ? "✓ " : "") + "tv.lumbuz.stream  (Yerel / TV)",
                "Özel sunucu adresi gir…",
                "Ev ağında otomatik bul"
        };
        AlertDialog shown = new AlertDialog.Builder(this)
                .setTitle("Sunucu seç")
                .setItems(items, (d, i) -> {
                    dialog = null;
                    if (i == 0) useUrl(URL_ONLINE);
                    else if (i == 1) useUrl(URL_LOCAL_TV);
                    else if (i == 2) showAddressDialog(ADDRESS_HINT);
                    else startDiscovery();
                })
                .setNegativeButton("Kapat", (d, w) -> {
                    if (offline) load(currentUrl());
                })
                .setOnCancelListener(d -> {
                    if (offline) load(currentUrl());
                })
                .show();
        shown.setOnDismissListener(d -> {
            if (dialog == shown) dialog = null;
        });
        dialog = shown;
    }

    private void startDiscovery() {
        if (dialog != null && dialog.isShowing()) {
            dialog.dismiss();
            dialog = null;
        }
        showStatus("LUMBUZ\n\nAğda Lumbuz sunucusu aranıyor…");
        discover(servers -> {
            if (servers.size() == 1) {
                Toast.makeText(this, "Bulundu: " + servers.get(0)[1], Toast.LENGTH_SHORT).show();
            }
            pickServer(servers, "Ağda Lumbuz sunucusu bulunamadı. Bilgisayar açık ve aynı ağda mı? Adresi elle de girebilirsiniz.");
        });
    }

    // Tek sunucu bulunduysa ona bağlanır, birden fazlaysa hangisi olduğunu sorar, hiç yoksa adres sorar.
    private void pickServer(List<String[]> servers, String notFoundMessage) {
        if (servers.size() == 1) {
            useUrl(servers.get(0)[0]);
            return;
        }
        if (servers.isEmpty()) {
            showAddressDialog(notFoundMessage);
            return;
        }
        if (dialog != null && dialog.isShowing()) return;
        String[] labels = new String[servers.size()];
        for (int i = 0; i < labels.length; i++) {
            labels[i] = servers.get(i)[1] + "  (" + displayHost(servers.get(i)[0]) + ")";
        }
        handler.removeCallbacks(retry);
        AlertDialog shown = new AlertDialog.Builder(this)
                .setTitle("Hangi Lumbuz'a bağlanılsın?")
                .setItems(labels, (d, i) -> useUrl(servers.get(i)[0]))
                .setNegativeButton("Adresi elle gir", (d, w) -> {
                    dialog = null;
                    showAddressDialog(ADDRESS_HINT);
                })
                .setOnCancelListener(d -> {
                    if (offline) load(currentUrl());
                })
                .show();
        shown.setOnDismissListener(d -> {
            if (dialog == shown) dialog = null;
        });
        dialog = shown;
    }

    // Tek bir UDP yayını gönderir ("HOMEFLIX?"); ağdaki Lumbuz sunucusu "HOMEFLIX <port> <ad>" diye cevap verir (mesajlar eski adla kaldı, eski sürümlerle uyumlu olsun diye).
    // Ağdaki bütün sunucuların cevabı toplanır. Üç deneme yaklaşık üç saniye sürer.
    private void discover(Found cb) {
        if (searching) return;
        searching = true;
        new Thread(() -> {
            List<String[]> found = new ArrayList<>();
            List<String> seen = new ArrayList<>();
            try (DatagramSocket sock = new DatagramSocket()) {
                sock.setBroadcast(true);
                sock.setSoTimeout(400);
                byte[] q = QUESTION.getBytes(StandardCharsets.UTF_8);
                byte[] buf = new byte[256];
                for (int i = 0; i < 3; i++) {
                    for (InetAddress b : broadcastAddresses()) {
                        try {
                            sock.send(new DatagramPacket(q, q.length, b, DISCOVERY_PORT));
                        } catch (Exception ignored) {
                        }
                    }
                    long end = System.currentTimeMillis() + 1000;
                    while (System.currentTimeMillis() < end) {
                        DatagramPacket p = new DatagramPacket(buf, buf.length);
                        try {
                            sock.receive(p);
                        } catch (SocketTimeoutException e) {
                            continue;
                        }
                        String[] parts = new String(p.getData(), 0, p.getLength(), StandardCharsets.UTF_8).trim().split(" ", 3);
                        if (parts.length >= 2 && "HOMEFLIX".equals(parts[0])) {
                            try {
                                String url = "http://" + p.getAddress().getHostAddress() + ":" + Integer.parseInt(parts[1]);
                                if (!seen.contains(url)) {
                                    seen.add(url);
                                    found.add(new String[]{url, parts.length > 2 ? parts[2] : url});
                                }
                            } catch (NumberFormatException ignored) {
                            }
                        }
                    }
                }
            } catch (Exception ignored) {
            }
            handler.post(() -> {
                searching = false;
                cb.on(found);
            });
        }, "lumbuz-discovery").start();
    }

    private List<InetAddress> broadcastAddresses() {
        List<InetAddress> out = new ArrayList<>();
        try {
            out.add(InetAddress.getByName("255.255.255.255"));
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    if (ia.getBroadcast() != null && !out.contains(ia.getBroadcast())) out.add(ia.getBroadcast());
                }
            }
        } catch (Exception ignored) {
        }
        return out;
    }

    private void hideOffline() {
        searchedThisOutage = false;
        if (!offline) return;
        offline = false;
        offlineView.setVisibility(View.GONE);
        web.requestFocus();
    }

    private static boolean isIpOrLocalhost(String host) {
        if (host == null) return false;
        String h = host.toLowerCase(Locale.ROOT);
        return "localhost".equals(h) || h.matches("^\\d{1,3}(\\.\\d{1,3}){3}$");
    }

    private String normalizeUrl(String raw) {
        if (raw == null) return currentUrl();
        String u = raw.trim();
        if (u.isEmpty()) return currentUrl();
        String lower = u.toLowerCase(Locale.ROOT);
        if (lower.startsWith("javascript:") || lower.startsWith("file:")
                || lower.startsWith("data:") || lower.startsWith("content:")) {
            return currentUrl();
        }
        if (u.contains("://")) {
            Uri check = Uri.parse(u);
            String scheme = check.getScheme();
            if (scheme == null || (!"http".equalsIgnoreCase(scheme) && !"https".equalsIgnoreCase(scheme))) {
                return currentUrl();
            }
            u = ("http".equalsIgnoreCase(scheme) ? "http://" : "https://") + u.substring(u.indexOf("://") + 3);
        } else {
            int slash = u.indexOf('/');
            String authority = slash >= 0 ? u.substring(0, slash) : u;
            String lowerAuth = authority.toLowerCase(Locale.ROOT);
            boolean localOrIp = authority.matches("^\\d{1,3}(\\.\\d{1,3}){3}(:\\d+)?$")
                    || "localhost".equals(lowerAuth)
                    || lowerAuth.startsWith("localhost:")
                    || authority.contains(":");
            u = (localOrIp ? "http://" : "https://") + u;
        }
        Uri uri = Uri.parse(u);
        String scheme = uri.getScheme();
        String host = uri.getHost();
        if (host == null || host.isEmpty() || host.contains(" ")) return currentUrl();
        int port = uri.getPort();
        String path = uri.getPath();
        if (path == null || "/".equals(path)) path = "";
        if ("http".equals(scheme) && port == -1 && isIpOrLocalhost(host)) {
            port = 5000;
        }
        StringBuilder out = new StringBuilder();
        out.append(scheme).append("://").append(host);
        if (port != -1) out.append(':').append(port);
        out.append(path);
        if (uri.getQuery() != null && !uri.getQuery().isEmpty()) {
            out.append('?').append(uri.getQuery());
        }
        return out.toString();
    }

    private static String displayHost(String url) {
        if (url == null) return "";
        String auth = Uri.parse(url).getAuthority();
        return (auth != null && !auth.isEmpty()) ? auth : url;
    }

    private static boolean sameUrl(String a, String b) {
        if (a == null || b == null) return false;
        String na = a.trim().replaceAll("/+$", "").toLowerCase(Locale.ROOT);
        String nb = b.trim().replaceAll("/+$", "").toLowerCase(Locale.ROOT);
        return na.equals(nb);
    }

    private void showAddressDialog(String message) {
        if (dialog != null && dialog.isShowing()) return;
        final EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(currentUrl());
        input.setSelectAllOnFocus(true);
        handler.removeCallbacks(retry);

        AlertDialog shown = new AlertDialog.Builder(this)
                .setTitle("Lumbuz sunucu adresi")
                .setMessage(message)
                .setView(input)
                .setPositiveButton("Bağlan", (d, w) -> {
                    String u = normalizeUrl(input.getText().toString());
                    useUrl(u);
                })
                .setNeutralButton("Otomatik bul", (d, w) -> startDiscovery())
                .setNegativeButton("İptal", (d, w) -> {
                    if (offline) load(currentUrl());
                })
                .setOnCancelListener(d -> {
                    if (offline) load(currentUrl());
                })
                .show();
        shown.setOnDismissListener(d -> {
            if (dialog == shown) dialog = null;
        });
        dialog = shown;
    }

    // ---- Tuşlar ----

    private void media(String action) {
        web.evaluateJavascript("window.hfTvMedia && window.hfTvMedia('" + action + "')", null);
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        switch (keyCode) {
            case KeyEvent.KEYCODE_MENU:
                showServerDialog();
                return true;
            case KeyEvent.KEYCODE_DPAD_CENTER:
            case KeyEvent.KEYCODE_ENTER:
                if (offline) {
                    showServerDialog();
                    return true;
                }
                break;
            case KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE:
                media("toggle");
                return true;
            case KeyEvent.KEYCODE_MEDIA_PLAY:
                media("play");
                return true;
            case KeyEvent.KEYCODE_MEDIA_PAUSE:
                media("pause");
                return true;
            case KeyEvent.KEYCODE_MEDIA_REWIND:
                media("back");
                return true;
            case KeyEvent.KEYCODE_MEDIA_FAST_FORWARD:
                media("fwd");
                return true;
            default:
                break;
        }

        // Tam ekran videoda sayfaya tuş gitmeyebilir; burada doğrudan yönet.
        if (customView != null && event.getRepeatCount() == 0) {
            switch (keyCode) {
                case KeyEvent.KEYCODE_DPAD_CENTER:
                case KeyEvent.KEYCODE_ENTER:
                    media("toggle");
                    return true;
                case KeyEvent.KEYCODE_DPAD_LEFT:
                    media("back");
                    return true;
                case KeyEvent.KEYCODE_DPAD_RIGHT:
                    media("fwd");
                    return true;
                case KeyEvent.KEYCODE_DPAD_UP:
                case KeyEvent.KEYCODE_DPAD_DOWN:
                    return true;
                default:
                    break;
            }
        }
        return super.onKeyDown(keyCode, event);
    }

    @Override
    public void onBackPressed() {
        if (offline) {
            super.onBackPressed();
        } else if (customView != null) {
            chrome.onHideCustomView();
        } else if (web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();
        web.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacks(retry);
        root.removeAllViews();
        web.destroy();
        super.onDestroy();
    }

    private String readAsset(String name) {
        try (InputStream in = getAssets().open(name)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        } catch (Exception e) {
            return "";
        }
    }
}
