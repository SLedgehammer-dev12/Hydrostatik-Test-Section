# Öğrenilen Dersler ve Korunma Notları

- `4-NGTL 0-GN-P-002-5007 R4` Madde 4.1: Test bölümü uzunluğu `<= 20.000 m` ve hacmi `<= 12.500 m³` olmalıdır.
- Madde 4.2: Minimum basınç Class 1–2 için `1.25 × P_dizayn`, Class 3–4 için `1.50 × P_dizayn`; maksimum basınç borunun `%100 SMYS` değerini aşamaz.
- Madde 5.6: Hidrolik yük hesabı 15 °C su yoğunluğu ile `ΔP = ρ · Δh · g / 100.000` (`g = 9.80665 m/s²`) formülüyle yapılır.
- Madde 10.4.3: Sıcaklık probları gömülü başlangıç/bitiş noktalarından 1'er m içeride ve arada en fazla `2.500 m` mesafeyle yerleştirilir.
- Farklı et kalınlıkları tek bölümde birleştirilirse kontrol muhafazakâr olarak en düşük kot (`P_max`) × en ince et kalınlığı (`WT`) üzerinden yapılmalıdır.
- `.DWG` dosyaları `dwg2dxf` ile geçici `.DXF`'e çevrilirken `00_04.DWG`–`20_24.DWG` gibi paftalarda `PR_ENK_KM`, `PR_YAZ`, `PR_ARAZIYUZEYI`, `CVRL_ETKALINLIĞI`, `PR_OZELGECIS_ADI` katmanları bulunur; katman isimleri farklı projelerde değişebileceğinden genel geometrik fallback her zaman korunmalıdır.
- Farklı BOTAŞ/yüklenici DWG şablonları `PR_ENK_KM`/`PR_ENK_Z`/`PR_BORU_UST`, `Prf Kilometre`/`Prf Arazi Kotu`/`Prf Kirmizi Kot`, `BOY_YAZI`/`BORU_USTU`, `MVS_PROFIL_KM`/`Profil Yazi`, `BOY_SOME_TABLO_YAZI` ve `KM_TABSOM` katmanlarını kullanabilir ve antet verileri `PaperSpace (Layout)` içinde bulunabilir; bu nedenle tüm katman isimleri Türkçe ASCII normalize edilip şerit (strip) bazlı ayrıştırılmalıdır.
- `PR_YAZ` içinde eğik/kurplu `20.00–22.25 m` ara mesafe bantları `spread > 0.5` yüzünden kot bandı gibi görünebilir; `%85–%15` çeyrekler açıklığı (`<= 0.6`) ve kardeş bant yüksek kot kontrolüyle kesin elenmeli, zemin vs boru kotu seçiminde daha yüksek ortalama zemin kotu olmalıdır.
- AutoCAD üretimi `rotation=90/180/270` PDF'lerde PyMuPDF `words` ve `drawings` koordinatları döndürülmemiş `mediabox` uzayında gelir; daima `page.rotation_matrix` ile görsel `page.rect` koordinatlarına çevrilmelidir. Ayrıca API 5L malzeme sınıfı (`Gr.B`, `X42..X80`) tespit edildiğinde açık SMYS yoksa mutlaka standart `SMYS (MPa)` atanmalıdır (varsayılan `415 MPa`'ya düşmek `X42`/`X46` için tehlikeli üst limit hatası doğurur).
- Generic DXF fallback'te UTM Northing (`>4.0M m`) veya kağıt koordinatları `(-200..4500 m)` dışındaysa reddedilmeli ve `points` her zaman `kp_m` sırasına dizildikten sonra `WallThicknessSegment` üretilmelidir.
