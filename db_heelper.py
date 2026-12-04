import os
from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import RealDictCursor
import streamlit as st

load_dotenv()


def get_database_url():
    """Secrets veya ortam değişkenlerinden Neon PostgreSQL bağlantı adresini okur."""
    url = (
        st.secrets.get("database_url", "")
        or os.getenv("database_url", "")
        or os.getenv("DATABASE_URL", "")
    )
    return str(url).strip()


def is_db_configured():
    return bool(get_database_url())


def _get_connection():
    url = get_database_url()
    if not url:
        raise ValueError(
            "secrets.toml dosyasında 'database_url' tanımlı değil!"
        )
    return psycopg2.connect(url)


@st.cache_resource(show_spinner=False)
def init_db():
    """Neon DB üzerinde değerlendirme tablosu yoksa otomatik oluşturur."""
    if not is_db_configured():
        return False

    create_sql = """
    CREATE TABLE IF NOT EXISTS ogrenci_degerlendirmeleri (
        modul TEXT NOT NULL,
        ogrenci_adi TEXT NOT NULL,
        puan TEXT,
        dosya_adi TEXT,
        detayli_rapor TEXT,
        ham_icerik TEXT,
        drive_link TEXT,
        folder_id TEXT,
        updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (modul, ogrenci_adi)
    );
    """
    with _get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(create_sql)
        conn.commit()
    return True


@st.cache_data(ttl=60, show_spinner=False)
def load_module_records(modul: str):
    """Belirtilen modüle ('crm', 'sql', 'pbi', 'ml') ait tüm öğrenci kayıtlarını sözlük olarak döndürür."""
    if not is_db_configured():
        return {}

    query = """
    SELECT ogrenci_adi, puan, dosya_adi, detayli_rapor, ham_icerik, drive_link, folder_id
    FROM ogrenci_degerlendirmeleri
    WHERE modul = %s
    ORDER BY ogrenci_adi ASC;
    """
    records = {}
    with _get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (modul,))
            for row in cur.fetchall():
                records[row["ogrenci_adi"]] = {
                    "puan": row["puan"] or "-",
                    "dosya_adi": row["dosya_adi"] or "-",
                    "detayli_rapor": row["detayli_rapor"] or "",
                    "ham_icerik": row["ham_icerik"] or "",
                    "drive_link": row["drive_link"] or "",
                    "folder_id": row["folder_id"] or "",
                }
    return records


def upsert_student_record(
    modul: str,
    ogrenci_adi: str,
    puan: str,
    dosya_adi: str,
    detayli_rapor: str,
    ham_icerik: str = "",
    drive_link: str = "",
    folder_id: str = "",
):
    """Öğrencinin değerlendirmesini Neon DB'ye yazar; kayıt varsa günceller."""
    upsert_sql = """
    INSERT INTO ogrenci_degerlendirmeleri
        (modul, ogrenci_adi, puan, dosya_adi, detayli_rapor, ham_icerik, drive_link, folder_id, updated_at)
    VALUES
        (%s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
    ON CONFLICT (modul, ogrenci_adi)
    DO UPDATE SET
        puan = EXCLUDED.puan,
        dosya_adi = EXCLUDED.dosya_adi,
        detayli_rapor = EXCLUDED.detayli_rapor,
        ham_icerik = EXCLUDED.ham_icerik,
        drive_link = EXCLUDED.drive_link,
        folder_id = EXCLUDED.folder_id,
        updated_at = CURRENT_TIMESTAMP;
    """
    with _get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                upsert_sql,
                (
                    modul,
                    ogrenci_adi,
                    puan,
                    dosya_adi,
                    detayli_rapor,
                    ham_icerik or "",
                    drive_link or "",
                    folder_id or "",
                ),
            )
        conn.commit()
    load_module_records.clear()


def update_student_raw_content(modul: str, ogrenci_adi: str, ham_icerik: str):
    """Sadece öğrencinin ham ödev içeriğini (örn. eksik SQL kodunu) 0 token ile günceller."""
    sql = """
    UPDATE ogrenci_degerlendirmeleri
    SET ham_icerik = %s, updated_at = CURRENT_TIMESTAMP
    WHERE modul = %s AND ogrenci_adi = %s;
    """
    with _get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (ham_icerik or "", modul, ogrenci_adi))
        conn.commit()
    load_module_records.clear()