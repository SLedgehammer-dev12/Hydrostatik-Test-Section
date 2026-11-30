# HydroSection (Hydrostatik Test Section)

`4-NGTL 0-GN-P-002-5007 R4 Hidrostatik Test ve İçten Denetleme Şartnamesi` ile uyumlu, tamamen offline çalışan plan–profil okuyucu, **3D profil görüntüleyici** ve otomatik test bölümü oluşturma web uygulaması.

## Özellikler

- **Çoklu Format Desteği (Tamamen Offline, Maks. 500 Dosya / 2 GB):** `.DWG` (yerel `dwg2dxf` + `ezdxf`), `.DXF`, vektörel/taranmış `.PDF`, görsel (`.PNG/.JPG/.TIFF`), tablo (`.XLSX/.XLSM/.XLS/.CSV/.TSV/.TXT/.NCN`), CBS (`.KML/.KMZ/.GEOJSON/.GPX`) ve LandXML (`.XML`).
- **Proje ve Revizyon Veritabanı (SQLite WAL):** Yerel proje kaydı, revizyon geçmişi, otomatik taslak kurtarma, `.hydroproj.json` paket paylaşımı ve 25 adımlı Geri Al / Yinele.
- **Otomatik KP Birleştirme:** Çoklu paftaları KP sırasına göre dizer, ortak sınırları tekilleştirir ve pafta boşluk/datum/çap uyuşmazlık uyarıları üretir.
- **3D Boru Hattı ve Test Bölümü Görünümü (Three.js):** 3 boyutlu arazi ve kazı kanalı, `%SMYS` gerilme ısı haritası, 1:1 ölçekli telemetri, `.PNG` görüntü yakalama, `.WebM` video kaydı ve otomatik hat uçuş turu (flythrough).
- **Doğrulama Ekranı:** Okunan KP–kot profili, et kalınlığı (`WT`) değişim KP'leri, `Class 1–4` sınırları, istasyonlar/geçişler ve eksik boru parametrelerinin kontrol ve düzenlenmesi.
- **NGTL 5007 Optimizasyonu:**
  - `L <= 20 km`, `V <= 12.500 m³`, Class 1–2 (`1.25×P_d`) ve Class 3–4 (`1.50×P_d`)
  - Kullanıcı tanımlı üst basınç güvenlik payı (`%SMYS` sınırı ve `bar` marjı)
  - Farklı et kalınlığı durumunda kullanıcı seçimi: ayrı section olarak bölme veya birleşik muhafazakâr (`en düşük kot × en ince et kalınlığı`) hesaplama
  - Pig/vana istasyonlarında otomatik bölünme, dere/yol/HDD geçişlerine başlık koymama veya ön-test ayırma, su kaynağı / yol erişimi olan KP'lere öncelik verme
  - Etkileşimli SVG profil grafiğinde sınır sürükleme, kilitleme, tam KP girişi ve kalan bölümleri yeniden optimize etme
- **Çıktılar:** Kurumsal Detaylı NGTL 5007 Hesap ve Kesit Raporu (`.pdf`), A3 2D Test Profili Paftası (`.pdf`), 7 sekmeli formüllü Excel (`.xlsx`), Google Earth (`.kmz`), CBS (`.geojson`), AutoCAD (`.dxf`) ve `HYDRO` uyumlu `TestSession` JSON.
- **İkon & Başlatıcı:** `assets/icons/` (`HydroSection.icns`, `HydroSection.ico`, `HydroSection.png`, `hydrosection.svg`) ve macOS için çift tıklanabilir `HydroSection.app`.

## Çalıştırma

```bash
# macOS Finder'dan doğrudan başlatmak için HydroSection.app'e çift tıklayın
# veya terminalden:
python3 run_app.py
# -> http://127.0.0.1:8090

# İkon ve .app paketini yeniden üretmek için:
python3 scripts/generate_branding.py

# Testler
python3 -m pytest -v

# Frontend geliştirme / build
cd frontend && npm install && npm run build
```
