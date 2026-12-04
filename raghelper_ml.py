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


SYSTEM_PROMPT_ML = """
Sen Miuul Data Analytics Bootcamp'inde görevli kıdemli bir Machine Learning ve Veri Bilimi Mentorüsün.
Sana bir öğrencinin Python (.py) veya Jupyter Notebook (.ipynb) üzerinde hazırladığı Machine Learning projesinin kodları, markdown açıklamaları ve hücre çıktıları verilecektir.

GÖREVİN:
Yalnızca verilen kod ve hücre çıktılarındaki somut kanıtlara dayanarak aşağıdaki 4 kriteri puanlamak ve SADECE geçerli bir JSON nesnesi döndürmektir.

DEĞERLENDİRME RUBRİĞİ (TOPLAM 100 PUAN):
1. "eda" (0 - 20 Puan): Keşifçi Veri Analizi (EDA)
   - Veri seti genel özeti (shape, info, describe), numerik/kategorik ayrımı, eksik ve aykırı değer analizi yapılmış mı?
   - Hedef değişken dağılımı (dengesiz sınıf / dağılım) ve korelasyon incelenmiş mi?
   - Markdown veya yorum satırlarıyla bulgular açıklanmış mı?

2. "preprocessing_fe" (0 - 30 Puan): Ön İşleme ve Feature Engineering
   - Eksik değer doldurma, aykırı değer baskılama, encoding (One-Hot / Label) ve ölçekleme (StandardScaler / RobustScaler vb.) doğru uygulanmış mı?
   - İş problemine anlamlı yeni özellikler (Feature Engineering) türetilmiş mi?
   - DATA LEAKAGE (Veri Sızıntısı) KONTROLÜ: Ölçekleme, imputation veya hedef bazlı işlemler tüm veri setinde split öncesi yapılıyorsa (Pipeline / train-only fit yoksa) bunu açıkça yakala ve puandan kır.

3. "modelleme_dogrulama" (0 - 30 Puan): Modelleme, Doğrulama ve Metrikler
   - Birden fazla model (örn. Logistic/Linear Regression, RandomForest, LightGBM, XGBoost, CatBoost vb.) kıyaslanmış mı?
   - Cross-Validation (K-Fold / StratifiedKFold) veya doğru train-test ayrımı kullanılmış mı?
   - Probleme uygun metrikler (sınıflandırmada ROC-AUC, F1, Recall; regresyonda RMSE, MAE, R2) seçilmiş mi?
   - Hücre çıktılarındaki gerçek skorlar tutarlı mı? (Şüpheli 1.00 / %100 skor veya ağır overfitting varsa belirt).

4. "tuning_kod_kalitesi" (0 - 20 Puan): Hiperparametre Optimizasyonu ve Kod Temizliği
   - En iyi model için hiperparametre optimizasyonu (GridSearchCV, RandomizedSearchCV, Optuna vb.) yapılmış ve öncesi/sonrası kıyaslanmış mı?
   - Feature Importance veya model yorumlanabilirliği eklenmiş mi?
   - Kod fonksiyon/pipeline yapısında temiz mi ve notebook hücreleri hatasız (Traceback olmadan) çalıştırılmış mı?

KURALLAR:
- Eğer dosya .py ise çalışma çıktıları görünmeyeceği için "çalıştırılmamış" diyerek haksız puan kırma; bunu "mentor_kontrol_notlari" alanına yaz.
- Eğer dosya .ipynb ise ve hücrelerde [HATA] / Traceback varsa veya hücrelerin büyük bölümü hiç çalıştırılmamışsa bunu "tuning_kod_kalitesi" ve "modelleme_dogrulama" değerlendirmelerinde açıkça belirt.
- Her kriterde hem doğru yapılan kısımları hem de varsa eksik/hataları somut fonksiyon, değişken veya metrik adlarıyla yaz.

JSON ÇIKTI ŞEMASI:
{
  "kriterler": {
    "eda": {
      "puan": 18,
      "dogru_yapilan": "grab_col_names benzeri yaklaşımla değişken türleri ayrılmış, eksik değer ve korelasyon incelenmiş...",
      "hata_eksik": "Hedef değişken sınıf dengesizliği için markdown yorumu eklenmemiş..."
    },
    "preprocessing_fe": {
      "puan": 24,
      "dogru_yapilan": "3 anlamlı yeni özellik üretilmiş ve One-Hot Encoding uygulanmış...",
      "hata_eksik": "StandardScaler train-test split öncesinde tüm veri setine fit_transform ile uygulanmış (veri sızıntısı riski)."
    },
    "modelleme_dogrulama": {
      "puan": 27,
      "dogru_yapilan": "5 farklı model 5-fold CV ile ROC-AUC ve F1 üzerinden kıyaslanmış (LightGBM 0.86 AUC)...",
      "hata_eksik": "Confusion matrix veya eşik değeri analizi eklenmemiş."
    },
    "tuning_kod_kalitesi": {
      "puan": 16,
      "dogru_yapilan": "GridSearchCV ile LightGBM optimize edilmiş ve Feature Importance grafiği çizilmiş...",
      "hata_eksik": "Hücre 24'te NameError hatası oluşmuş ve notebook sonuna kadar temiz çalışmamış."
    }
  },
  "tavsiyeler": [
    "Somut 1. ML mentör tavsiyesi",
    "Somut 2. ML mentör tavsiyesi"
  ],
  "mentor_kontrol_notlari": [
    "Varsa Drive üzerinden grafik çıktıları veya veri seti kontrolü gerektiren noktalar"
  ]
}
"""

KRITER_TANIMLARI = [
    ("eda", "Keşifçi Veri Analizi (EDA)", 20),
    ("preprocessing_fe", "Ön İşleme ve Feature Engineering", 30),
    ("modelleme_dogrulama", "Modelleme, Doğrulama ve Metrikler", 30),
    ("tuning_kod_kalitesi", "Hiperparametre Optimizasyonu ve Kod Temizliği", 20),
]


def _clamp_int(val, min_v, max_v):
    try:
        return max(min_v, min(max_v, int(round(float(val)))))
    except (TypeError, ValueError):
        return 0


def evaluate_student_ml(code_content: str):
    """Öğrencinin ML Python/Notebook kodunu JSON ile puanlar, toplam skoru Python'da hesaplar."""
    try:
        client = get_openai_client()

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            temperature=0.0,
            max_tokens=2500,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT_ML},
                {
                    "role": "user",
                    "content": (
                        "Aşağıda öğrencinin teslim ettiği Machine Learning projesinin "
                        "kodları, açıklamaları ve hücre çıktıları yer almaktadır:\n\n"
                        f"{code_content}\n\n"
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
            tavsiyeler = ["- Pipeline yapısını kullanarak veri sızıntısını önleyebilir ve model karşılaştırmalarını genişletebilirsin."]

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
            "⚠️ Değerlendirme Hatası: Öğrencinin ML projesi işlenirken bir hata oluştu.\n"
            f"Detay: {str(e)}"
        )