# Lumbuz TV (Android TV & Telefon APK)

Lumbuz sunucusunu Android TV'de (Google TV dahil) ve Android telefonlarda açan uygulama. Aynı APK ikisinde de çalışır; TV'de kumanda ve TV düzeni, telefonda ise dokunmatik telefon düzeni kullanılır.

## Kullanım

1. APK'yı TV'ye veya telefona kurun, açın. Uygulama varsayılan olarak **`https://lumbuz.stream`** adresine bağlanır.
2. Sunucuyu **`https://tv.lumbuz.stream`** olarak değiştirmek, özel adres girmek veya ev ağındaki (`UDP 5099`) yerel sunucuyu otomatik bulmak için:
   - **Ayarlar > Sunucu** sekmesini açın (hem TV'de hem telefonda çalışır),
   - Oturum açma (**Giriş**) ekranındaki **Sunucu değiştir** düğmesine tıklayın/dokunun,
   - Bağlantı yok ekranında **OK** tuşuna basın veya ekrana dokunun,
   - TV kumandasında **MENU** tuşuna basın.
3. Seçtiğiniz sunucu adresi cihazda hatırlanır.

Kumanda: yön tuşları gezinir, merkez tuşu tıklar, geri tuşu geri gider. Oynatıcıda play/pause, ileri/geri sarma tuşları çalışır; tam ekranda sol/sağ ±10 sn, merkez oynat/durdur. Yerel ağ keşfi kullanılacaksa sunucu bilgisayarda `./run.sh --headless` (gerekirse `5000/tcp` ve `5099/udp` açık) çalışıyor olmalıdır.

## A) GitHub Actions ile derleme (bilgisayara bir şey kurmadan)

Bu klasör veya `.github/workflows/android-tv.yml` dosyası güncellenip push edildiğinde APK otomatik derlenir.
Manuel derlemek için: GitHub > Actions > "Android TV APK" > Run workflow > varsayılan sunucu adresini (`https://lumbuz.stream`) yazın.
Bitince "lumbuz-tv-apk" çıktısından APK'yı indirin.

## B) Linux'ta yerel derleme (yaklaşık 1 GB indirme)

```bash
sudo apt install openjdk-17-jdk unzip curl
# Gradle 8.9 (apt'teki sürüm çok eski)
curl -s "https://get.sdkman.io" | bash && source ~/.sdkman/bin/sdkman-init.sh && sdk install gradle 8.9
# Android komut satırı araçları: developer.android.com/studio#command-line-tools-only
mkdir -p ~/android-sdk/cmdline-tools && unzip commandlinetools-linux-*.zip -d ~/android-sdk/cmdline-tools && mv ~/android-sdk/cmdline-tools/cmdline-tools ~/android-sdk/cmdline-tools/latest
export ANDROID_HOME=~/android-sdk
export PATH=$PATH:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools
yes | sdkmanager --licenses
sdkmanager "platforms;android-34" "build-tools;34.0.0" "platform-tools"

cd android-tv
gradle assembleDebug -PserverUrl=https://lumbuz.stream
```

APK: `app/build/outputs/apk/debug/app-debug.apk`

## TV'ye yükleme

TV'de Geliştirici seçenekleri > ağ/USB hata ayıklamayı açın, sonra:

```bash
adb connect <tv-ip>:5555
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Ya da APK'yı USB bellek / "Send Files to TV" ile aktarıp TV'de açın (bilinmeyen kaynaklara izin gerekir).
