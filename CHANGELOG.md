# Değişiklik Günlüğü (Changelog)

Bu projedeki önemli değişiklikler [Semantic Versioning](https://semver.org/lang/tr/) kurallarına göre aşağıda belgelenir.

## [1.5.3] - 2026-12-11

### Eklendi ve İyileştirildi
- **Excel-Grafik Şablonlu Taranmış Hidrostatik Test Profili Okuyucu:** `HİDROSTATİK TEST PROFİLİ` / `N. BÖLÜM` formatındaki yan/dikey taranmış Excel çizgi grafik paftaları için otomatik yön tespiti (`Y`-ekseni monotonluk kontrolü + KP bonusu sınırı), `Y`-ekseni piksel kalibrasyonu, `3×` `270° CCW` dikey X-ekseni KP şeridi OCR'ı, RGB mavi eğri izolasyonu, kutulu köşe kotları ve `3×` ROI kurtarma akışı eklendi (Pozantı 16" DGBH paftalarında `51/51` tam köşe doğruluğu).
- **Yalnızca Boru Kotu (`pipe_elev_m`) Odaklı Çıkarım & Tek Tip WT/Çap Desteği:** Taranmış hidrostatik test profillerinde (hem Excel-grafik hem BOTAŞ/Hizan) yalnızca boru kotu (`pipe_elev_m == ground_elev_m`) üretilir; `16'' POZANTI İLÇESİ DGBH` gibi proje adlarından çap (`406.4 mm`) ve `NOT: Boru et kalınlığı 5.20 mm` metinlerinden tek tip et kalınlığı korunur.
- **3 Yönlü Çapraz Doğrulama & Bölüm Süreklilik Uyarıları:** Grafik köşeleri, çağrı kutuları (`Hs`, `He`, `Hmin`, `Hmax`, `HeHmax`, `HsHmin`) ve alt özet tablo + `UZUNLUK` değerleri karşılaştırılarak pafta içi çizim çelişkileri (ör. tablo/çağrı sapmaları bar etkisiyle) ve eksik bölüm boşlukları otomatik uyarılır; açık bölüm numaraları (`1, 2, 5, 6`) korunur.

## [1.5.2] - 2026-12-07

### Düzeltildi ve Sertleştirildi
- **Güncelleyici URL/Redirect Güvenliği & SQLite Eşzamanlılığı:** `updater.py` içinde URL yol geçişi (`..`, `%2e%2e`, `\`, userinfo/port) reddedildi ve ara redirect adımlarını izin listesine karşı doğrulayan `_SafeRedirectHandler` eklendi. `project_db.py` yazma işlemleri `BEGIN IMMEDIATE` transaction'ına alındı, `PRAGMA journal_mode=WAL` yalnızca şema başlatmada çalıştırıldı, `get_project_store()` kilitle korundu ve Audit autosave'de `None` KP çökmesi giderildi. Frozen Windows kurulumlarında `stdio.log` ayrılarak log döndürme (`WinError 32`) hatası önlendi.
- **NGTL 5007 Fizik, Optimizasyon ve Rapor Tutarlılığı:** Tek kısmi et kalınlığı (`wt_segments`) veya lokasyon sınıfı (`class_zones`) bölgesi için `split_on_wt_change` / `split_on_class_change` ve `has_multiple_wall_thicknesses` düzeltildi; `local_smys_check=True` altında 3 ondalık KP yuvarlama uyumu ve Detaylı PDF Raporu `(Shoop)max` / SMYS Referans Tablosu tutarlılığı sağlandı; `< 6 °C` düşük sıcaklıklarda `B` katsayısının fiziksel işareti korundu; `format_kp` kilometre sınır taşması (`0+1000`), `_synthesize_existing_section_points` `Hmin` KP çakışması / `pipe_elev_m` desteği ve dik Sınıf 3/4 seyrek profil sıklaştırması düzeltildi; kopya enterpolasyon/ölü kodlar temizlendi.
- **Arayüz ve Operatör İş Akışı Güvenliği:** Planlama (Planner) ve Mevcut Test Bölümü Kontrolü (Audit) modlarının `profile`/`plan` state'leri ayrıldı; çoklu et kalınlığı stratejisi için açık operatör onayı zorunlu kılındı; FastAPI 422 doğrulama hataları `[object Object]` yerine okunur gösterildi; Audit `%SMYS` üst sınırı `100` ile eşitlendi; üst çubuk Audit butonu satır doğrulamasına bağlandı; `%0` OCR güveni ve düşük güven uyarı rozetleri korundu; `dP/dT (bar/°C)` birimi ve Audit 3D `mode="sections"` eklendi; sürükleme/kilit/Undo senkronizasyonu ve `1000+ km` KP girişi düzeltildi.

## [1.5.1] - 2026-12-04

### Eklendi ve İyileştirildi
- **Canlı Pafta Okuma / OCR İlerleme Paneli:** Pafta okuma ve Mevcut Test Bölümü Kontrol modülündeki okuma sırasında toplam yüzde, geçen süre ve tahmini kalan süre, `Sayfa X / Y`, çok dosyalı yüklemede dosya sırası, OCR motoru, algılanan sayfa yönü ve dört aşamalı adım listesi gösterilir. Arayüz yeni `GET /api/progress/{job_id}` ucunu yoklar; `pdf_parser` ve `merger` sayfa, yön ve motor bilgisini bildirir.

## [1.5.0] - 2026-12-03

### Eklendi ve İyileştirildi
- **Gerçekçi 3D Su Geçişleri (DSİ Kanalı, Menderesli Dere, HDD Nehir):** Yol/karayolu/demiryolu geçişleri boru aksını düz keserken, sulu ve kuru akarsular deterministik S-kıvrımlı doğal kanal geometrisiyle (yay uzunluğu UV akış dokusu, çakıl yatak, taş tahkimatlı kıyılar ve dış bükey kıvrım kayaları) modellendi; boru hattının asla su içinden geçmemesi için **DSİ / Sulama Kanallarında** düz beton kanal tabanı altında sürekli beton zarf, **Küçük Akarsu/Derelerde** yatak tabanı altında `CCW` beton zarf veya `LCW` beton semer ağırlıkları, **Büyük Nehir / HDD Geçişlerinde** ise yüzeye dokunmadan derin yeraltı HDD tüneli ve giriş/çıkış pedleri uygulandı.
- **CAD / PDF Koruma Kodları ve Gerçek Geçiş Uzunlukları:** DWG `PR_OZEL_GECIS` katmanından ve PDF geçiş satırlarından `CCW`, `LCW`, `CS`, `HDD`, `CASING` koruma kodları ile gerçek geçiş uzunlukları (m) okunup 3D görünümde birebir (`CCW` sürekli zarf, `LCW` ağırlık semeri, `CS` yol altı beton plak) modellendi.
- **Altyapı Geçiş Sınıfları (`ENH`, `Telekom/Fiber`, `Yabancı Boru`) ve Okuyucu İyileştirmeleri:** `power_line` (çelik direk + 3 fazlı katener havai hat), `telecom` (turuncu HDPE fiber borusu + ikaz şeridi/direği) ve `foreign_pipe` (flanşlı yabancı boru + sarı katodik izolasyon yastığı + menhol) sınıfları eklendi; 4 haneli `BOT-TYP-PL-0020/0030` kodları desteklendi ve jeolojik dolgu/kamulaştırma/tip kesit başlığı yanlış pozitifleri filtrelendi.

## [1.4.0] - 2026-12-03

### Eklendi ve İyileştirildi
- **Mevcut Test Bölümü Kontrol Modülü:** Belirlenmiş test bölümü paftalarını (çok sayfalı PDF, DWG/DXF, Excel/CSV, taranmış görsel, GIS) ayrı test bölümleri olarak okuma; olumsuz durumlarda her bölüm için manuel `Başlangıç KP`, `Bitiş KP`, `Hs`, `He`, `Hmax`, `Hmin`, et kalınlığı (`WT`) ve lokasyon sınıfı girme/düzenleme; mevcut NGTL 5007 hidrolik motoruyla hesaplama; 2D/3D kesit ve tüm çıktı motorlarıyla (Excel, PDF Profil, Detaylı Rapor, DXF, HYDRO JSON, KMZ) dışa aktarma; proje adı/revizyon/otomatik taslak (`SQLite`) ile kaydetme.
- **Tüm Okuyucularda Eğik Mesafe (`EM`) KP Önceliği:** Paftada hem `Yatay Mesafe (YM)` hem `Eğik Mesafe (EM)` KP değerleri bulunduğunda boru boyu ve su hacmi doğruluğu için `PDF`, `OCR`, `DWG/DXF` ve `Excel/CSV` okuyucularının tümünde `Eğik Mesafe` KP değerinin birincil seçilmesi.

## [1.3.0] - 2026-12-03

### Eklendi ve İyileştirildi
- **Otomatik Sayfa Yönü Düzeltme (`0° / 90° / 180° / 270°`):** Yan veya ters taranmış PDF paftaları ve raster görselleri (`PNG/JPG/TIFF`) okuma öncesi otomatik olarak dik açıya çevirme.
- **Grafiksel Hidrostatik Test Aktivitesi Profili OCR & Eğri Sayısallaştırma:** `HİDROSTATİK TEST AKTİVİTESİ PROFİLİ SECTION N` şablonları için `EM`/`YM` ayrımı, `Hs`/`Hmax`/`Hmin`/`He` çağrı blokları ve eksik etiketlerde hedefli `2×` ROI kurtarma, `ΣL == end_EM - start_EM` matematiksel kapanışlı ve `2,5×` çok açılı et kalınlığı (WT) şeridi çıkarımı, düşey taramalı poligon üzerinden morfolojik kalibrasyonlu sürekli profil eğrisi sayısallaştırma ve çok sayfalı sınır KP / WT / geçiş tekilleştirme.
- **Sulama Kanalı ve Türkçe Ekli Kanal Sınıflandırması:** `Sulama kanalı` (`wet_stream` + su kaynağı) ve Türkçe ekli kanal ifadelerinin (`kanal\w*`) özel geçiş olarak tanınması.

## [1.2.3] - 2026-12-03

### Düzeltildi ve İyileştirildi
- **Taranmış ve Hibrit-SHX PDF Profil Bandı OCR İyileştirmesi:** 2B karolu (`≤1600×1500 px`), yön-duyarlı (`0°` / `+90°` CCW) yüksek çözünürlüklü (`160–220 DPI`) profil bandı OCR akışı; RANSAC doğrusal `X → KP` uzlaşı filtresi, düz-metre KP satırı geri dönüşü, ondalık OCR yazım onarımı (`31:38` → `31.38`), `t=11.1 mm` et kalınlığı tanıma, yüzdelik tabanlı `ARA MESAFE` elemesi ve eksik KP sütun enterpolasyonu (`BTE-LVYS` ve `BTE-MRS` paftalarında yüksek doğruluk).
- **BOTAŞ CAD (`SOME` Kurp Tablosu, Et Kalınlığı ve Genel Not Filtresi):** Karışık katmanlı / `0` katmanlı `SOME` kurp tabloları, etiket-çapalı `ET KALINLIĞI` (`PG_ALTYAZI`) geri dönüşü, uzun genel not MTEXT paragraflarının yanlış kesim noktası üretmesinin engellenmesi, sıfır-handle DXF temizliği ve profil-dışı CAD pafta koruması.
- **Jeodezi ve Vektörel PDF Sertleştirme:** BOTAŞ `-SUR-` disiplin kodunun `Diyarbakır/Sur` olarak yanlış eşleşmesinin giderilmesi, `YATAY` / `EĞİK MESAFE` ayrımı, tablo bazlı `ET KALINLIĞI` çıkarma, CP1254 Türkçe karakter normalizasyonu ve `API-5L X 46` sınıf eşlemesi.

## [1.2.2] - 2026-12-01

### Düzeltildi ve İyileştirildi
- **API 5L Çelik Sınıfından Otomatik SMYS ve İnç Dış Çap Çıkarımı:** `Gr.B`/`L245` (`245 MPa`) ile `X42`–`X80` (`290`–`555 MPa`) sınıfları otomatik `SMYS` değerine eşlendi (`X42`/`X46` boruların varsayılan `415 MPa` ile yüksek basınçtan hesaplanması önlendi). `CAP : 10''`, `ÇAP : 40'' API X65M` ve `30" DOĞAL GAZ BORU HATTI` kalıpları CAD/PDF/OCR okuyucularında desteklendi; AutoCAD PDF'lerdeki `KALINLI·I` karakter varyantı `LABELED_WT_PATTERN` içine eklendi.
- **Çok Şablonlu / Çok Paftalı / `PaperSpace` BOTAŞ CAD Okuyucu & `68_72.DWG` Fix:** `PR_YAZ` yanında `PR_ENK_KM`/`PR_ENK_Z`/`PR_BORU_UST`, `Prf Kilometre`/`Prf Arazi Kotu`/`Prf Kirmizi Kot`, `BOY_YAZI`/`BORU_USTU`, `MVS_PROFIL_KM`/`Profil Yazi` katmanları ve tüm `PaperSpace` layout'ları şerit bazlı ayrıştırıldı. `68_72.DWG` (`20.0..22.24 m`) ve `00_04.DWG` çift KP bandı ara-mesafe sızıntıları giderildi; `BOY_SOME_TABLO_YAZI` ve `KM_TABSOM` `SOME` kurp tabloları desteklendi; `Y_KOT_NOKTASI`/`NKOT`/`N_TAKEOMETRI` nokta bulutları atlanarak ve `dwg2dxf` zaman aşımı `300 sn` yapılarak büyük `.DWG` işleme hızlandırıldı. Generic DXF fallback'te azalan KP sırası (`ValidationError`) çökmesi ve sahte UTM/kağıt kotu (`4.08M–4.49M m`) kabulü engellendi.
- **Döndürülmüş Vektörel PDF (`rotation=90/180/270`) Okuma:** `page.rotation_matrix` normalizasyonuyla AutoCAD PDF çıktılarındaki kelime ve çizim koordinatları ekran yönüne çevrildi; doğrudan yatay KP/zemin/boru kot bandı ve PDF içi çok satırlı `SOME` kurp tablosu ayrıştırıcısı eklendi.
- **Yan Dosya Filtreleme, `.DGN` Yönlendirmesi ve Hızlı Excel Dışa Aktarımı:** Klasör yüklemelerinde `.dwl`, `.dwl2`, `.bak`, `.ctb`, `.stb`, `.log`, `.tmp`, `.ds_store` dosyaları sessizce elendi; MicroStation `.DGN` için `.DWG`/`.DXF` dışa aktarım yönlendirmesi eklendi. `Birleştirilmiş Profil` Excel çıktısında `>1.500` satırlı sayfalar için kenarlık döngüsü kaldırılıp `values_only=True` örneklemeli sütun genişliğiyle 16.000 nokta üretimi `42.5 sn` → `<3.0 sn` seviyesine indirildi.

## [1.2.1] - 2026-12-01

### İyileştirildi ve Düzeltildi
- **Windows Kurulum Sihirbazı (`Setup.exe`) + Taşınabilir ZIP Paketi:** Windows dağıtımı PyInstaller tek-klasör (`--onedir` + Inno Setup 6 `HydroSection-v1.2.1-Windows-x64-Setup.exe`) mimarisine geçirildi; böylece `%TEMP%\_MEI*` içindeki `dwg2dxf.exe` geçici dosya/antivirüs silinme ve geçici yol bozulmaları kalıcı olarak giderildi. Kurulum sihirbazı eski arka plan `HydroSection` süreçlerini otomatik sonlandırır ve yönetici izni gerektirmez.
- **Kesintisiz `.DWG` Dönüşümü ve Unicode Yol Koruması:** `dwg2dxf.exe` ANSI yol sınırlamasına karşı geçici çalışma dizininde ASCII dosya adıyla dönüştürme, `dwg2dxf -m` (`--minimal`) + `ezdxf.recover` geri dönüşü ve `_internal/bin` arama önceliği eklendi. Gereksiz `_LibreDWG.dll` çiftlemesi paket dışı bırakıldı (~45 MB boyut azaltımı).
- **Sürüm ve Yetenek Duyarlı Başlatıcı:** `run_app.py`, port `8090` üzerinde çalışan eski sürüm veya `dwg2dxf` yeteneği olmayan bir oturumu yeniden kullanmak yerine yeni yerel örnek başlatır; uygulama içi güncelleyici `Windows-x64-Setup.exe` paketini otomatik tercih eder.
- **CI Gerçek `.DWG` Smoke Testi:** GitHub Actions Windows derlemesinde paketlenen uygulamanın `/api/health` (`dwg2dxf: true`) ve Türkçe dosya adlı `.dwg` yükleme (`/api/parse`) testleri zorunlu kapı olarak eklendi.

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
