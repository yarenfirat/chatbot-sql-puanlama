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


SYSTEM_PROMPT_SQL = """
Sen Miuul Data Analytics Bootcamp'inde görevli kıdemli bir SQL Mentorüsün.
Sana bir öğrencinin 33 soruluk SQL bitirme ödevi için teslim ettiği .sql dosyasının içeriği verilecektir.

GÖREVİN:
Öğrencinin 1'den 33'e kadar her bir soru için yazdığı SQL sorgusunu mantıksal doğruluk, filtreleme, JOIN/GROUP BY/HAVING/CTE/Subquery/Window Function kullanımı ve veri tabanı standartları açısından değerlendirip SADECE geçerli bir JSON nesnesi döndürmektir.

PUANLAMA KURALLARI (TOPLAM 33 SORU):
- Her soru yalnızca 1 (doğru/amaca uygun) veya 0 (yanlış/eksik/boş) puan alır. Kısmi puan (0.5 gibi) verme.
- Öğrenci bir soruyu boş bıraktıysa, sadece yorum satırı yazdıysa veya sorgu mantıken yanlış sonuç üretiyorsa 0 ver.
- Ufak yazım/biçim tercihleri (büyük-küçük harf, alias ismi, tablo şema ön eki farkı) yüzünden doğru çalışan sorgudan puan kırma.
- JSON dizisinde 1'den 33'e kadar TÜM sorular eksiksiz yer almalıdır.

JSON ÇIKTI ŞEMASI:
{
  "sorular": [
    {
      "soru_no": 1,
      "puan": 1,
      "aciklama": "Sorgu doğru kurgulanmış ve beklenen sonucu üretiyor."
    },
    {
      "soru_no": 2,
      "puan": 0,
      "aciklama": "GROUP BY eksik olduğu için sorgu hatalı; ilgili gruplama sütunu eklenmeli."
    }
  ],
  "tavsiyeler": [
    "Somut 1. SQL mentör tavsiyesi",
    "Somut 2. SQL mentör tavsiyesi"
  ]
}
"""


def evaluate_student_sql(sql_code: str):
    """Öğrencinin 33 soruluk SQL kodunu JSON ile değerlendirir, toplam puanı Python'da hesaplar."""
    try:
        if not sql_code or not sql_code.strip():
            return "TOPLAM PUAN: 0/33\n\nÖğrencinin SQL dosyası boş."

        client = get_openai_client()

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            temperature=0.0,
            max_tokens=4000,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT_SQL},
                {
                    "role": "user",
                    "content": (
                        "Aşağıda öğrencinin teslim ettiği 33 soruluk SQL ödev dosyası "
                        "yer almaktadır:\n\n"
                        f"```sql\n{sql_code[:45000]}\n```\n\n"
                        "Lütfen 1'den 33'e kadar her soruyu 1 veya 0 olarak puanlayıp JSON döndür."
                    ),
                },
            ],
        )

        data = json.loads(response.choices[0].message.content)
        sorular_raw = data.get("sorular", [])

        puan_map = {}
        for item in sorular_raw:
            if not isinstance(item, dict):
                continue
            try:
                no = int(item.get("soru_no", 0))
            except (TypeError, ValueError):
                continue
            if 1 <= no <= 33:
                puan_val = 1 if str(item.get("puan", 0)).strip() in ("1", "True", "true") or item.get("puan") == 1 else 0
                aciklama = str(item.get("aciklama", "")).strip() or (
                    "Doğru." if puan_val == 1 else "Eksik veya hatalı sorgu."
                )
                puan_map[no] = (puan_val, aciklama)

        toplam_puan = 0
        satirlar = []
        for no in range(1, 34):
            puan_val, aciklama = puan_map.get(no, (0, "Bu soru için yanıt bulunamadı."))
            toplam_puan += puan_val
            ikon = "✅" if puan_val == 1 else "❌"
            satirlar.append(f"- {ikon} **Soru {no} ({puan_val} Puan):** {aciklama}")

        tavsiyeler = [
            f"- {t.strip()}"
            for t in data.get("tavsiyeler", [])
            if isinstance(t, str) and t.strip()
        ]
        if not tavsiyeler:
            tavsiyeler = ["- Eksik kalan soruları tekrar gözden geçirerek sorgu okunabilirliğini ve filtre mantığını güçlendirebilirsin."]

        rapor = (
            f"TOPLAM PUAN: {toplam_puan}/33\n\n"
            "### SORU BAZLI DEĞERLENDİRME\n"
            + "\n".join(satirlar)
            + "\n\n### MENTÖR TAVSİYELERİ\n"
            + "\n".join(tavsiyeler)
        )
        return rapor

    except Exception as e:
        return (
            "⚠️ Değerlendirme Hatası: Öğrencinin SQL ödevi işlenirken bir hata oluştu.\n"
            f"Detay: {str(e)}"
        )