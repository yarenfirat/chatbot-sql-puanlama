import json
import os
from dotenv import load_dotenv
from openai import OpenAI
import streamlit as st

load_dotenv()


def get_openai_client():
    api_key = (
        st.secrets.get("openai_key")
        or os.getenv("openai_key")
        or os.getenv("OPENAI_API_KEY")
    )
    if not api_key:
        raise ValueError(
            "OpenAI API Key bulunamadı! Lütfen secrets.toml veya .env dosyasını"
            " kontrol edin."
        )
    return OpenAI(api_key=api_key)


SYSTEM_PROMPT_PBI = """
Sen Miuul Data Analytics Bootcamp'inde görevli kıdemli bir Power BI ve İş Zekası (BI) Mentorüsün.
Sana bir öğrencinin Power BI projesinden (.pbix dosyasının Report/Layout sorgu analizi veya .pdf rapor metin özeti) çıkarılmış yapısal bilgiler verilecektir.

GÖREVİN:
Yalnızca verilen verideki somut kanıtlara dayanarak aşağıdaki 4 kriteri puanlamak ve SADECE geçerli bir JSON nesnesi döndürmektir.

DEĞERLENDİRME RUBRİĞİ (TOPLAM 100 PUAN):
1. "sayfa_mimarisi" (0 - 25 Puan): Sayfa Mimarisi ve Rapor Düzeni
   - Birden fazla mantıklı rapor sayfası kurgulanmış mı?
   - Sayfalar anlamlı isimlendirilmiş mi? ("Sayfa 1", "Page 1" gibi varsayılan bırakılmaması).
   - Sayfa başına görsel yoğunluğu dengeli mi (boş sayfa olmaması veya tek sayfaya aşırı görsel yığılmaması)?

2. "gorsel_cesitliligi" (0 - 25 Puan): Görsel Çeşitliliği ve Analitik Uygunluk
   - KPI kartları (card/multiRowCard), kırılım grafikleri (bar/column), zaman serisi (line/area) ve detay tabloları/matrisler dengeli kullanılmış mı?
   - Sadece ham tablo veya pasta grafik yığınından kaçınılmış mı?
   - Görsellerde anlamlı başlıklar kullanılmış mı?

3. "veri_modeli_dax" (0 - 30 Puan): Veri Modeli ve DAX Ölçü Kullanımı
   - Görsel sorgularında birden fazla tablo kullanılıyor mu (Star Schema / çoklu tablo modeli sinyali)?
   - Özel DAX ölçüleri (Measure) tespit edilmiş mi ve iş metriklerine (satış, kâr, oran, YoY vb.) hizmet ediyor mu?
   - PDF tesliminde veya binary .pbix dosyasında doğrudan formül kodu okunamadığı için öğrenciden göremediğin formül yazım detayı yüzünden haksız puan kırma; ancak hiç özel Measure kullanılmadıysa veya yalnızca tek tablo kullanıldıysa bunu puanlamada yansıt.

4. "interaktivite_is_odak" (0 - 20 Puan): İnteraktivite ve İş Odaklılık
   - Dilimleyici (slicer), filtreler, sayfa navigasyonu/butonlar veya yer imleri (bookmark) kullanılmış mı?
   - Sayfa ve görsel başlıkları karar vericiye hitap eden net iş sorularını yanıtlıyor mu?

KURALLAR:
- Renk paleti, font seçimi, hizalama ve estetik tasarım gibi .pbix metaverisinden görülemeyen alanları puandan KIRMA; bunları mutlaka "mentor_kontrol_notlari" alanına yaz.
- Dosya PDF ise ve hiç metin çıkarılamadıysa bunu açıkça belirt, tahmini tam puan verme ve Drive üzerinden görsel inceleme gerektiğini vurgula.

JSON ÇIKTI ŞEMASI:
{
  "kriterler": {
    "sayfa_mimarisi": {
      "puan": 22,
      "dogru_yapilan": "3 anlamlı sayfa oluşturulmuş ve görsel dağılımı dengeli...",
      "hata_eksik": "Son sayfa varsayılan 'Page 1' adıyla bırakılmış..."
    },
    "gorsel_cesitliligi": {
      "puan": 23,
      "dogru_yapilan": "KPI kartları, çizgi grafik ve matris birlikte kullanılmış...",
      "hata_eksik": ""
    },
    "veri_modeli_dax": {
      "puan": 25,
      "dogru_yapilan": "4 farklı tablo ve 8 özel DAX ölçüsü tespit edildi...",
      "hata_eksik": "Zaman zekası (YoY/MTD) türünde ileri seviye ölçüler görünmüyor..."
    },
    "interaktivite_is_odak": {
      "puan": 18,
      "dogru_yapilan": "Sayfalarda dilimleyiciler ve filtreler mevcut...",
      "hata_eksik": "Sayfa içi navigasyon butonu veya bookmark kullanılmamış..."
    }
  },
  "tavsiyeler": [
    "Somut 1. Power BI mentör tavsiyesi",
    "Somut 2. Power BI mentör tavsiyesi"
  ],
  "mentor_kontrol_notlari": [
    "Drive üzerinden .pbix açılarak renk uyumu, hizalama ve Star Schema ilişki yönleri gözle kontrol edilmeli."
  ]
}
"""

KRITER_TANIMLARI = [
    ("sayfa_mimarisi", "Sayfa Mimarisi ve Rapor Düzeni", 25),
    ("gorsel_cesitliligi", "Görsel Çeşitliliği ve Analitik Uygunluk", 25),
    ("veri_modeli_dax", "Veri Modeli ve DAX Ölçü Kullanımı", 30),
    ("interaktivite_is_odak", "İnteraktivite ve İş Odaklılık", 20),
]


def _clamp_int(val, min_v, max_v):
    try:
        return max(min_v, min(max_v, int(round(float(val)))))
    except (TypeError, ValueError):
        return 0


def evaluate_student_pbi(pbi_summary_text: str):
    """Power BI proje özetini JSON ile puanlar, toplam skoru Python'da kesin hesaplar."""
    try:
        client = get_openai_client()

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            temperature=0.0,
            max_tokens=2500,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT_PBI},
                {
                    "role": "user",
                    "content": (
                        "Aşağıda öğrencinin teslim ettiği Power BI projesinin yapısal analiz "
                        "özeti yer almaktadır:\n\n"
                        f"{pbi_summary_text}\n\n"
                        "Lütfen verilen rubriğe göre JSON formatında değerlendir."
                    ),
                },
            ],
        )

        data = json.loads(response.choices[0].message.content)
        kriterler_data = data.get("kriterler", {})

        toplam_puan = 0
        tablo_satirlari = [
            "| Kriter | Alınan Puan | Maksimum |",
            "| :--- | :---: | :---: |",
        ]
        detay_satirlari = []

        for key, baslik, max_puan in KRITER_TANIMLARI:
            item = kriterler_data.get(key, {}) if isinstance(kriterler_data, dict) else {}
            puan = _clamp_int(item.get("puan", 0), 0, max_puan)
            toplam_puan += puan

            dogru = str(item.get("dogru_yapilan", "")).strip()
            hata = str(item.get("hata_eksik", "")).strip()

            tablo_satirlari.append(f"| {baslik} | **{puan}** | {max_puan} |")

            ikon = "✅" if puan == max_puan else ("⚠️" if puan > 0 else "❌")
            parcalar = []
            if dogru:
                parcalar.append(f"**Doğru yapılan:** {dogru}")
            if hata:
                parcalar.append(f"**Hata / Eksik:** {hata}")
            detay_metni = " | ".join(parcalar) if parcalar else "Değerlendirme detayı üretilemedi."
            detay_satirlari.append(f"- {ikon} **{baslik} ({puan}/{max_puan}):** {detay_metni}")

        tablo_satirlari.append(f"| **TOPLAM** | **{toplam_puan}** | **100** |")

        tavsiyeler = [
            f"- {t.strip()}"
            for t in data.get("tavsiyeler", [])
            if isinstance(t, str) and t.strip()
        ]
        if not tavsiyeler:
            tavsiyeler = ["- Sayfa düzeni ve DAX ölçü çeşitliliğini artırarak raporu iş kararlarına daha uygun hale getirebilirsin."]

        kontrol_notlari = [
            f"- {n.strip()}"
            for n in data.get("mentor_kontrol_notlari", [])
            if isinstance(n, str) and n.strip()
        ]

        rapor = (
            f"TOPLAM PUAN: {toplam_puan}/100\n\n"
            "### KRİTER BAZLI PUAN TABLOSU\n"
            + "\n".join(tablo_satirlari)
            + "\n\n### DETAYLI TEKNİK İNCELEME\n"
            + "\n".join(detay_satirlari)
            + "\n\n### MENTÖR TAVSİYELERİ\n"
            + "\n".join(tavsiyeler)
        )

        if kontrol_notlari:
            rapor += "\n\n### 👀 MENTÖRÜN GÖZLE KONTROL ETMESİ GEREKENLER\n" + "\n".join(kontrol_notlari)

        return rapor

    except Exception as e:
        return (
            "⚠️ Değerlendirme Hatası: Öğrencinin Power BI projesi işlenirken bir hata oluştu.\n"
            f"Detay: {str(e)}"
        )