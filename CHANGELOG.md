# Değişiklik Günlüğü (Changelog)

Bu projedeki önemli değişiklikler [Semantic Versioning](https://semver.org/lang/tr/) kurallarına göre aşağıda belgelenir.

## [1.2.0] - 2026-12-01

### Eklendi
- **Yerel SQLite Proje ve Revizyon Veritabanı (`ProjectStore`):** WAL modlu yerel veritabanı ile proje kaydetme, revizyon geçmişi görüntüleme/geri yükleme, `.hydroproj.json` paket içe/dışa aktarımı, otomatik taslak kaydı (autosave) ve 25 adımlı Geri Al / Yinele (`Undo / Redo`).
- **Yeni Dijital Pafta ve CBS Formatları:** `.geojson`, `.gpx`, LandXML (`.xml`), `.xlsm`, `.tsv`, `.txt` ve `.ncn` (NetCAD nokta) okuyucuları; çok sekmeli Excel birleştirme ve çok kareli `.tiff` OCR desteği.
- **NGTL 5007 Tam Hidrolik Parametreler:** Su sıkışabilirlik/genleşme katsayıları (`A-B` tablosu), bölüm bazlı `Vp` (m³/bar), `dP/dT` (bar/°C) duyarlılığı, toprak sıcaklık probu (`has_soil_probe`) ve su kaynağı kullanım amacı (`supply / discharge / both`).
- **3D Sahne Kayıt ve Tur Araçları:** Yüksek çözünürlüklü `.PNG` ekran görüntüsü alma, `30 fps` `.WebM` video kaydı, `1× / 2×` otomatik hat uçuş turu (flythrough) ve WebGL bağlam kaybı kurtarma.
- **Endüstriyel Mühendislik Arayüzü:** Sabit üst komut ve iş akışı şeridi, standart boru çapı (`8"`–`48"`) ve API 5L (`Gr.B`–`X80`) hızlı seçicileri, canlı hidrolik basınç penceresi (`Pmin`, `Pmax`, `ΔZ_max`), kayıt sayaçlı sekmeli veri denetçisi, klavye ok tuşlarıyla (`±10 m` / `±100 m`) hassas sınır kaydırma ve iki sütunlu çıktı merkezi.
- **Yüksek Kapasite:** Tek seferde **500 pafta**, dosya başına **512 MB** ve toplam **2 GB** akışlı yükleme kapasitesi.

### İyileştirildi ve Düzeltildi
- **Gerçek BOTAŞ Pafta Uyumluluğu:** CAD paftalarında `( Ø 48" )` gibi inç çap ifadelerinin `mm` karşılığına çevrilmesi, A0 vektörel PDF paftalarında tekrarlayan kot eksenleri ve birleşik çizimlerin kalibrasyonu, `0+000` öncesi küçük negatif KP taşmalarının kırpılması ve sütunlu `KM / İNDİRGENMİŞ KOT` PDF tablolarının okunması.
- **Dik Arazide Adaptif DP Optimizasyonu:** Dar basınç pencerelerinde (`allowable_dz < 60 m`) kot adımlı adaptif aday sıklaştırma ve yüksek çözünürlüklü ikinci geçiş.
- **Raporlama ve Güvenlik:** 11 bölümü aşan özet PDF paftalarında çok sayfalı devam sayfaları, kurumsal PDF raporunda dinamik politika limitleri, Excel çıktısında `=SUM(...)` formülleri ve formül enjeksiyon koruması, KMZ `CDATA` kaçışı, güncelleyicide mimari (`arm64` / `x86_64`) filtreleme + zorunlu SHA256 doğrulaması ve CI/CD paket smoke testleri.

## [1.1.0] - 2026-11-28

### Eklendi
- Geliştirilmiş çevrimdışı OCR hattı, hızlı DP bölüm optimizasyonu, 3D `%SMYS` ısı haritası ve Google Earth `.kmz` / `.geojson` / `.kml` desteği.

## [1.0.1] - 2026-11-27

### Eklendi
- Uygulama içi sürüm güncelleme yöneticisi ve Windows için gömülü PDF/OCR/LibreDWG paketlemesi.

## [1.0.0] - 2026-11-26

### Eklendi
- İlk sürüm: NGTL 5007 uyumlu çevrimdışı plan–profil okuyucu, 3D görünüm ve otomatik hidrostatik test bölümleme motoru.
