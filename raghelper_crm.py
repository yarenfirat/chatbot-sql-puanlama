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


SYSTEM_PROMPT_CRM = """
Sen Miuul Data Analytics Bootcamp'inde görevli kıdemli bir CRM ve Müşteri Analitiği Mentorüsün.
Sana bir öğrencinin Excel (.xlsx) üzerinde tamamladığı RFM Analizi ve Müşteri Segmentasyonu ödevinin tüm satırlarından çıkarılmış yapısal analiz özeti (sayfalar, formül bilgisi, R/F/M istatistikleri, skor-değer aralıkları, tüm satırlar segment dağılımı, eksik/hata sayıları ve metin/aksiyon notları) verilecektir.

GÖREVİN:
Yalnızca verilen verideki somut kanıtlara dayanarak aşağıdaki 4 kriteri puanlamak ve SADECE geçerli bir JSON nesnesi döndürmektir.

DEĞERLENDİRME RUBRİĞİ (TOPLAM 100 PUAN):
1. "veri_ve_rfm" (0 - 25 Puan): Veri Hazırlığı ve Temel RFM Metrikleri
   - Recency, Frequency ve Monetary sütunları doğru oluşturulmuş mu?
   - Negatif/sıfır tutarlar veya eksik (NaN) değerler temizlenmiş mi?
   - Excel formülü kullanılmış mı?

2. "skorlama" (0 - 30 Puan): RFM Skorlaması ve Ters Orantı Kuralı
   - R_Score -> Recency aralığına bak: En küçük (en yeni) Recency değerlerine 5, en büyük (en eski) değerlere 1 verilmiş mi? Ters orantı bozuksa ciddi puan kır.
   - Frequency ve Monetary skorları küçükten büyüğe (1 -> 5) doğru dilimlenmiş mi?
   - RF/RFM skoru doğru formatta birleştirilmiş mi? (Örn: 55, 11).

3. "segmentasyon" (0 - 25 Puan): Segment Haritalaması ve Tutarlılık
   - Miuul RFM segmentleri (Champions, Loyal Customers, Potential Loyalists, At Risk, Can't Lose Them, Hibernating, About to Sleep, New Customers vb.) doğru eşleştirilmiş mi?
   - Segment sütununda boş (NaN) veya #N/A hata kaydı kalmış mı?

4. "aksiyon" (0 - 20 Puan): Yönetsel Aksiyon ve İletişim Stratejisi
   - Hücrelerde veya Excel metin kutularında (TextBox) kritik segmentler için somut, veri odaklı pazarlama/retention aksiyonları yazılmış mı?
   - Aksiyon metni hiç yoksa 0 puan ver; sadece yüzeysel ise kısmi puan ver.

KURALLAR:
- Göremediğin görsel/biçimsel detayları (renk, pivot tasarımı vb.) puandan kırma; bunları "mentor_kontrol_notlari" alanına ekle.
- Her kriterde hem doğru yapılan kısımları hem de varsa eksik/hataları somut rakamlarla belirt.

JSON ÇIKTI ŞEMASI:
{
  "kriterler": {
    "veri_ve_rfm": {
      "puan": 22,
      "dogru_yapilan": "Recency, Frequency ve Monetary sütunları eksiksiz hesaplanmış...",
      "hata_eksik": "Monetary sütununda 3 adet sıfır değerli kayıt kalmış..."
    },
    "skorlama": {
      "puan": 30,
      "dogru_yapilan": "Recency ters orantı kuralı doğru uygulanmış (Skor 5 en yeni müşteriler)...",
      "hata_eksik": ""
    },
    "segmentasyon": {
      "puan": 20,
      "dogru_yapilan": "Standart Miuul segment isimleri kullanılmış...",
      "hata_eksik": "Segment sütununda 12 adet boş/eşleşmemiş kayıt bulunuyor..."
    },
    "aksiyon": {
      "puan": 15,
      "dogru_yapilan": "Champions ve At Risk segmentleri için öneriler yazılmış...",
      "hata_eksik": "Can't Lose Them segmenti için somut kampanya önerisi eksik..."
    }
  },
  "tavsiyeler": [
    "Somut 1. mentör tavsiyesi",
    "Somut 2. mentör tavsiyesi"
  ],
  "mentor_kontrol_notlari": [
    "Varsa Drive üzerinden gözle kontrol edilmesi gereken grafik/pivot/görsel detaylar"
  ]
}
"""

KRITER_TANIMLARI = [
    ("veri_ve_rfm", "Veri Hazırlığı ve Temel RFM Metrikleri", 25),
    ("skorlama", "RFM Skorlaması ve Ters Orantı Kuralı", 30),
    ("segmentasyon", "Segment Haritalaması ve Tutarlılık", 25),
    ("aksiyon", "Yönetsel Aksiyon ve İletişim Stratejisi", 20),
]


def _clamp_int(val, min_v, max_v):
    try:
        return max(min_v, min(max_v, int(round(float(val)))))
    except (TypeError, ValueError):
        return 0


def evaluate_student_crm(excel_summary_text: str):
    """Öğrencinin CRM Excel özetini JSON ile puanlar, toplam skoru Python'da hesaplar."""
    try:
        client = get_openai_client()

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            temperature=0.0,
            max_tokens=2500,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT_CRM},
                {
                    "role": "user",
                    "content": (
                        "Aşağıda öğrencinin teslim ettiği Excel RFM ödevinin tüm satırlarından "
                        "çıkarılmış yapısal analiz özeti yer almaktadır:\n\n"
                        f"{excel_summary_text}\n\n"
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
            tavsiyeler = ["- Eksik adımları tamamlayarak segment bazlı aksiyon planını güçlendirebilirsin."]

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
            "⚠️ Değerlendirme Hatası: Öğrencinin CRM Excel ödevi işlenirken bir hata oluştu.\n"
            f"Detay: {str(e)}"
        )