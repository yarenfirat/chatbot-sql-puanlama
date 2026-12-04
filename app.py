import io
import re
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

# Veritabanı Katmanı (Neon PostgreSQL)
from db_helper import (
    init_db,
    is_db_configured,
    load_module_records,
    update_student_raw_content,
    upsert_student_record,
)

# 1. Drive Servisi ve SQL Modülleri
from loaders_sql import (
    get_oauth_drive_service,
    get_sql_file_from_student_folder,
    list_student_folders as list_sql_student_folders,
)
from raghelper_sql import evaluate_student_sql

# 2. CRM Modülleri
from loaders_crm import (
    get_crm_excel_from_student_folder,
    list_crm_student_folders,
)
from raghelper_crm import evaluate_student_crm

# 3. Power BI Modülleri
from loaders_pbi import (
    get_pbi_file_from_student_folder,
    list_pbi_student_folders,
)
from raghelper_pbi import evaluate_student_pbi

# 4. Machine Learning Modülleri
from loaders_ml import (
    get_ml_file_from_student_folder,
    list_ml_student_folders,
)
from raghelper_ml import evaluate_student_ml

st.set_page_config(
    page_title="Miuul Mentor & AI Değerlendirme Portalı",
    layout="wide",
    page_icon="🎓",
)


# ==========================================
# YARDIMCI FONKSİYONLAR
# ==========================================
def temiz_puan_ayikla_sql(report_text):
    if not report_text or "Değerlendirme Hatası" in report_text:
        return "0/33"
    match = re.search(r"TOPLAM PUAN:\s*([^\n\r]+)", report_text, re.IGNORECASE)
    if not match:
        return "0/33"
    raw_puan = match.group(1).strip()
    frac_match = re.search(r"(\d+)\s*/\s*(\d+)", raw_puan)
    if frac_match:
        dogru, toplam = int(frac_match.group(1)), int(frac_match.group(2))
        if toplam == 33:
            return f"{min(33, max(0, dogru))}/33"
        if toplam > 0:
            return f"{min(33, max(0, round((dogru / toplam) * 33)))}/33"
    num_match = re.search(r"\b(\d+)\b", raw_puan)
    if num_match and int(num_match.group(1)) <= 33:
        return f"{int(num_match.group(1))}/33"
    return "0/33"


def temiz_puan_ayikla_100(report_text):
    if not report_text or "Değerlendirme Hatası" in report_text:
        return "0/100"
    match = re.search(r"TOPLAM PUAN:\s*([^\n\r]+)", report_text, re.IGNORECASE)
    if not match:
        return "0/100"
    raw_puan = match.group(1).strip()
    frac_match = re.search(r"(\d+)\s*/\s*(\d+)", raw_puan)
    if frac_match:
        dogru, toplam = int(frac_match.group(1)), int(frac_match.group(2))
        if toplam == 100:
            return f"{min(100, max(0, dogru))}/100"
        if toplam > 0:
            return f"{min(100, max(0, round((dogru / toplam) * 100)))}/100"
    num_match = re.search(r"\b(\d+)\b", raw_puan)
    if num_match and int(num_match.group(1)) <= 100:
        return f"{int(num_match.group(1))}/100"
    return "0/100"


def render_export_buttons(records_dict, modul_label, file_prefix, key_prefix):
    """Veritabanındaki güncel kayıtlardan anlık olarak SADECE Öğrenci Adı ve Puan içeren CSV/Excel üretir."""
    st.sidebar.subheader(f"📥 {modul_label} Çıktıları")
    if not records_dict:
        st.sidebar.caption("Henüz dışa aktarılacak kayıt yok.")
        return

    rows = [
        {"Öğrenci Adı": name, "Puan": info.get("puan", "Ödev Yok")}
        for name, info in sorted(records_dict.items(), key=lambda x: x[0].lower())
    ]
    df_export = pd.DataFrame(rows, columns=["Öğrenci Adı", "Puan"])

    csv_bytes = df_export.to_csv(index=False).encode("utf-8-sig")
    xlsx_buffer = io.BytesIO()
    df_export.to_excel(xlsx_buffer, index=False, engine="openpyxl")

    st.sidebar.download_button(
        f"📊 {modul_label} Notları (.xlsx)",
        xlsx_buffer.getvalue(),
        f"{file_prefix}.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"dl_{key_prefix}_xl",
    )
    st.sidebar.download_button(
        f"📄 {modul_label} Notları (.csv)",
        csv_bytes,
        f"{file_prefix}.csv",
        "text/csv",
        key=f"dl_{key_prefix}_csv",
    )


# Veritabanını Başlat
db_ready = False
if is_db_configured():
    try:
        db_ready = init_db()
    except Exception as e:
        st.error(f"❌ Neon DB bağlantı hatası: {e}")
else:
    st.warning(
        "⚠️ Kalıcı veritabanı bağlantısı ('database_url') secrets.toml içinde tanımlı değil. "
        "Raporları kalıcı saklamak için Neon DB bağlantı adresini ekleyin."
    )


# ==========================================
# 1. EN ÜST KATMAN: PORTAL GEZİNME PANELİ
# ==========================================
st.sidebar.title("🧭 Gezinme Paneli")
ana_alan = st.sidebar.radio(
    "Geçiş Yapılacak Alan:",
    ["🤖 AI Değerlendirme Hub'ı", "📊 Mentor Cockpit"],
    index=0,
)

st.sidebar.markdown("---")

# Güvenli Yönetici Girişi
st.sidebar.subheader("🔑 Yönetici Erişimi")
admin_password_input = st.sidebar.text_input(
    "Yönetici Şifresi",
    type="password",
    placeholder="Şifreyi giriniz...",
    key="global_admin_pass",
)
correct_password = st.secrets.get("admin_password")
is_admin = bool(correct_password and admin_password_input == correct_password)
service = None

if is_admin:
    st.sidebar.success("🔓 Yönetici Yetkisi Aktif")
    with st.sidebar:
        service = get_oauth_drive_service()
elif admin_password_input:
    st.sidebar.error("❌ Hatalı şifre!")

st.sidebar.markdown("---")

# ==========================================
# ALAN 1: MENTOR COCKPIT (Google Apps Script)
# ==========================================
if ana_alan == "📊 Mentor Cockpit":
    st.title("📊 Miuul Mentor Cockpit")
    st.caption("Google Apps Script üzerinde çalışan canlı mentör takip paneli.")

    cockpit_url = st.secrets.get("cockpit_url", "")

    if cockpit_url:
        col_c1, _ = st.columns([1, 4])
        with col_c1:
            st.link_button(
                "🔗 Paneli Yeni Sekmede Aç", cockpit_url, type="secondary"
            )
        st.markdown("---")
        components.iframe(cockpit_url, height=900, scrolling=True)
    else:
        st.warning("⚠️ 'cockpit_url' adresi secrets.toml içinde bulunamadı.")

# ==========================================
# ALAN 2: AI DEĞERLENDİRME HUB'I
# ==========================================
elif ana_alan == "🤖 AI Değerlendirme Hub'ı":
    secilen_modul = st.sidebar.selectbox(
        "📚 Değerlendirilecek Modülü Seçin:",
        [
            "CRM Analytics (Excel)",
            "SQL",
            "Power BI",
            "Machine Learning (Python)",
        ],
        index=1,
    )

    if not db_ready:
        st.stop()

    # ----------------------------------------------------
    # MODÜL 1: CRM ANALYTICS (EXCEL)
    # ----------------------------------------------------
    if secilen_modul == "CRM Analytics (Excel)":
        st.title("📑 CRM Analytics & Müşteri Segmentasyonu")
        st.caption(
            "Excel (.xlsx) üzerinden RFM skorları, segment eşleştirmeleri ve"
            " aksiyon kararlarının analizi."
        )

        CRM_ROOT_ID = st.secrets.get("crm_folder_id", "").strip()
        crm_records = load_module_records("crm")

        if is_admin and service:
            if st.sidebar.button(
                "🚀 CRM Ödevlerini Tara ve Puanla", key="btn_scan_crm"
            ):
                if not CRM_ROOT_ID:
                    st.sidebar.error(
                        "❌ secrets.toml dosyasında 'crm_folder_id' tanımlanmamış!"
                    )
                else:
                    folders = list_crm_student_folders(service, CRM_ROOT_ID)
                    total = len(folders)
                    if total == 0:
                        st.sidebar.warning("Drive klasöründe öğrenci klasörü bulunamadı.")
                    else:
                        pbar = st.sidebar.progress(0)
                        st_text = st.sidebar.empty()
                        atlanansayisi, taranansayisi = 0, 0

                        for idx, (s_name, f_id) in enumerate(folders.items(), start=1):
                            mevcut_puan = crm_records.get(s_name, {}).get("puan", "")
                            if (
                                re.match(r"^\d+/100$", str(mevcut_puan))
                                and mevcut_puan != "0/100"
                            ):
                                atlanansayisi += 1
                                pbar.progress(idx / total)
                                continue

                            taranansayisi += 1
                            st_text.text(f"[{idx}/{total}] {s_name} inceleniyor...")
                            ozet, msg, drive_link = get_crm_excel_from_student_folder(
                                service, f_id
                            )

                            if ozet:
                                try:
                                    report = evaluate_student_crm(ozet)
                                    puan = temiz_puan_ayikla_100(report)
                                except Exception as e:
                                    report, puan = f"⚠️ Değerlendirme Hatası: {str(e)}", "0/100"
                            else:
                                report, puan = f"Dosya durumu: {msg}", "Ödev Yok"

                            upsert_student_record(
                                modul="crm",
                                ogrenci_adi=s_name,
                                puan=puan,
                                dosya_adi=msg,
                                detayli_rapor=report,
                                ham_icerik=ozet if ozet else "",
                                drive_link=drive_link or "",
                                folder_id=f_id,
                            )
                            pbar.progress(idx / total)

                        st_text.empty()
                        pbar.empty()
                        st.sidebar.success(
                            f"🎉 Tamamlandı ({atlanansayisi} korundu, {taranansayisi} tarandı)!"
                        )
                        st.rerun()

        render_export_buttons(crm_records, "CRM", "tum_ogrenci_crm_puanlari", "crm")

        # CRM Sorgulama ve Yeniden Puanlama
        st.subheader("🔍 Öğrenci Detaylı CRM Raporu Sorgula")
        q_crm = st.text_input(
            "Öğrencinin Adını Yazın:", "", key="search_crm_student"
        )
        matched_crm = [s for s in crm_records.keys() if q_crm.lower() in s.lower()]

        if q_crm and matched_crm:
            sel_crm = st.selectbox(
                "Eşleşen Öğrenciler:", matched_crm, key="select_crm_student"
            )
            s_info = crm_records.get(sel_crm, {})
            puan = s_info.get("puan", "-")

            st.success(f"✅ Rapor Hazır (Dosya: {s_info.get('dosya_adi', '-')})")
            col_a, col_b = st.columns(2)
            col_a.info(f"**Öğrenci:** {sel_crm}")
            col_b.info(f"**Puan:** {puan}")

            if is_admin and service:
                if st.button(
                    f"🔄 {sel_crm} İçin CRM Ödevini Yeniden Değerlendir",
                    key="btn_recalc_crm",
                ):
                    with st.spinner(f"{sel_crm} için Excel ödevi yeniden inceleniyor..."):
                        f_id = s_info.get("folder_id")
                        if not f_id:
                            if not CRM_ROOT_ID:
                                st.error(
                                    "❌ secrets.toml dosyasında 'crm_folder_id' tanımlanmamış!"
                                )
                            else:
                                folders = list_crm_student_folders(service, CRM_ROOT_ID)
                                f_id = folders.get(sel_crm)

                        if f_id:
                            ozet, msg, drive_link = get_crm_excel_from_student_folder(
                                service, f_id
                            )
                            if ozet:
                                yeni_rapor = evaluate_student_crm(ozet)
                                yeni_puan = temiz_puan_ayikla_100(yeni_rapor)
                                upsert_student_record(
                                    modul="crm",
                                    ogrenci_adi=sel_crm,
                                    puan=yeni_puan,
                                    dosya_adi=msg,
                                    detayli_rapor=yeni_rapor,
                                    ham_icerik=ozet,
                                    drive_link=drive_link or "",
                                    folder_id=f_id,
                                )
                                st.success(f"🎉 Rapor Güncellendi! Yeni Puan: {yeni_puan}")
                                st.rerun()
                            else:
                                st.error(f"Dosya okunamadı: {msg}")
                        elif CRM_ROOT_ID:
                            st.error("Öğrencinin Drive klasör ID'sine ulaşılamadı.")

            st.markdown("### 📝 Detaylı Değerlendirme Raporu")
            st.markdown(s_info.get("detayli_rapor", "Rapor bulunamadı."))

            st.markdown("---")
            col_btn, _ = st.columns([2, 3])
            if s_info.get("drive_link"):
                with col_btn:
                    st.link_button(
                        "📂 Orijinal Excel Dosyasını Drive'da Aç",
                        s_info.get("drive_link"),
                    )

            if s_info.get("ham_icerik"):
                with st.expander(
                    "📑 Öğrencinin Teslim Ettiği Excel Tablolarını ve Metriklerini Gör",
                    expanded=True,
                ):
                    st.text(s_info.get("ham_icerik"))
        elif q_crm:
            st.info("Eşleşen öğrenci bulunamadı.")

    # ----------------------------------------------------
    # MODÜL 2: SQL
    # ----------------------------------------------------
    elif secilen_modul == "SQL":
        st.title("⚡ SQL Ödev Değerlendirme (33 Soru)")
        st.caption(
            "33 soruluk SQL bitirme ödevlerinin soru bazlı 1/0 puanlama ve"
            " teknik doğrulama analizi."
        )

        sql_records = load_module_records("sql")

        if is_admin and service:
            if st.sidebar.button(
                "🚀 SQL Eksikleri Tara ve Puanla", key="btn_scan_sql"
            ):
                folders = list_sql_student_folders()
                total = len(folders)
                if total == 0:
                    st.sidebar.warning("SQL öğrenci klasör listesi boş.")
                else:
                    pbar = st.sidebar.progress(0)
                    st_text = st.sidebar.empty()
                    atlanansayisi, taranansayisi = 0, 0

                    for idx, (s_name, f_id) in enumerate(folders.items(), start=1):
                        mevcut_puan = sql_records.get(s_name, {}).get("puan", "")
                        if (
                            re.match(r"^\d+/33$", str(mevcut_puan))
                            and mevcut_puan != "0/33"
                        ):
                            atlanansayisi += 1
                            pbar.progress(idx / total)
                            continue

                        taranansayisi += 1
                        st_text.text(f"[{idx}/{total}] {s_name} taranıyor...")
                        sql_kodu, msg = get_sql_file_from_student_folder(service, f_id)

                        if sql_kodu:
                            try:
                                report = evaluate_student_sql(sql_kodu)
                                puan = temiz_puan_ayikla_sql(report)
                            except Exception as e:
                                report, puan = f"⚠️ Değerlendirme Hatası: {str(e)}", "0/33"
                        else:
                            report, puan = f"Dosya durumu: {msg}", "Ödev Yok"

                        upsert_student_record(
                            modul="sql",
                            ogrenci_adi=s_name,
                            puan=puan,
                            dosya_adi=msg,
                            detayli_rapor=report,
                            ham_icerik=sql_kodu if sql_kodu else "",
                            drive_link="",
                            folder_id=f_id,
                        )
                        pbar.progress(idx / total)

                    st_text.empty()
                    pbar.empty()
                    st.sidebar.success(
                        f"🎉 Tamamlandı ({atlanansayisi} korundu, {taranansayisi} tarandı)!"
                    )
                    st.rerun()

            if st.sidebar.button(
                "📥 Eksik SQL Kodlarını Çek (0 Token)", key="btn_fetch_sql_code"
            ):
                folders = list_sql_student_folders()
                total = len(folders)
                if total > 0:
                    pbar = st.sidebar.progress(0)
                    st_text = st.sidebar.empty()
                    guncellenen = 0

                    for idx, (s_name, f_id) in enumerate(folders.items(), start=1):
                        if s_name in sql_records and not sql_records[s_name].get("ham_icerik"):
                            st_text.text(f"[{idx}/{total}] {s_name} SQL kodu alınıyor...")
                            sql_kodu, _ = get_sql_file_from_student_folder(service, f_id)
                            if sql_kodu:
                                update_student_raw_content("sql", s_name, sql_kodu)
                                guncellenen += 1
                        pbar.progress(idx / total)

                    st_text.empty()
                    pbar.empty()
                    st.sidebar.success(f"✅ {guncellenen} öğrencinin SQL kodu kaydedildi!")
                    st.rerun()

        render_export_buttons(sql_records, "SQL", "tum_ogrenci_sql_puanlari", "sql")

        # SQL Sorgulama ve Yeniden Puanlama
        st.subheader("🔍 Öğrenci Detaylı SQL Raporu Sorgula")
        student_folders = list_sql_student_folders()
        q_sql = st.text_input(
            "Öğrencinin Adını Yazın:", "", key="search_sql_student"
        )
        matched_sql = {
            n: fid for n, fid in student_folders.items() if q_sql.lower() in n.lower()
        }

        if q_sql and matched_sql:
            sel_sql = st.selectbox(
                "Eşleşen Öğrenciler:",
                list(matched_sql.keys()),
                key="select_sql_student",
            )
            s_info = sql_records.get(sel_sql)
            if s_info:
                puan = s_info.get("puan", "-")
                st.success(f"✅ Rapor Yüklendi (Dosya: {s_info.get('dosya_adi', '-')})")
                col_a, col_b = st.columns(2)
                col_a.info(f"**Öğrenci:** {sel_sql}")
                col_b.info(f"**Puan:** {puan}")

                if is_admin and service:
                    if st.button(
                        f"🔄 {sel_sql} İçin SQL'i Yeniden Değerlendir",
                        key="btn_recalc_single",
                    ):
                        with st.spinner(
                            f"{sel_sql} için dosya indiriliyor ve 33 soru baştan"
                            " inceleniyor..."
                        ):
                            fid = matched_sql.get(sel_sql)
                            sql_kodu, msg = get_sql_file_from_student_folder(service, fid)

                            if sql_kodu:
                                yeni_rapor = evaluate_student_sql(sql_kodu)
                                yeni_puan = temiz_puan_ayikla_sql(yeni_rapor)
                                upsert_student_record(
                                    modul="sql",
                                    ogrenci_adi=sel_sql,
                                    puan=yeni_puan,
                                    dosya_adi=msg,
                                    detayli_rapor=yeni_rapor,
                                    ham_icerik=sql_kodu,
                                    drive_link="",
                                    folder_id=fid,
                                )
                                st.success(f"🎉 Rapor Güncellendi! Yeni Puan: {yeni_puan}")
                                st.rerun()
                            else:
                                st.error(f"Dosya okunamadı: {msg}")

                st.markdown("### 📝 Detaylı Değerlendirme Raporu")
                st.markdown(s_info.get("detayli_rapor", "Rapor metni bulunamadı."))

                st.markdown("---")
                sql_kodu = s_info.get("ham_icerik")
                if sql_kodu:
                    with st.expander(
                        "📄 Öğrencinin Yüklediği Orijinal SQL Kodunu Gör", expanded=True
                    ):
                        st.code(sql_kodu, language="sql")
                else:
                    st.warning(
                        "ℹ️ SQL kodu henüz kaydedilmemiş. Yönetici panelinden 'Eksik SQL"
                        " Kodlarını Çek' butonuna basılabilir."
                    )
            else:
                st.warning("⚠️ Bu öğrenci henüz taranmamış.")
                if is_admin and service:
                    if st.button(
                        f"⚡ {sel_sql} İçin SQL Ödevini Şimdi Değerlendir",
                        key="btn_eval_unscanned_sql",
                    ):
                        with st.spinner(f"{sel_sql} inceleniyor..."):
                            fid = matched_sql.get(sel_sql)
                            sql_kodu, msg = get_sql_file_from_student_folder(service, fid)
                            if sql_kodu:
                                yeni_rapor = evaluate_student_sql(sql_kodu)
                                yeni_puan = temiz_puan_ayikla_sql(yeni_rapor)
                            else:
                                yeni_rapor, yeni_puan = f"Dosya durumu: {msg}", "Ödev Yok"
                            upsert_student_record(
                                modul="sql",
                                ogrenci_adi=sel_sql,
                                puan=yeni_puan,
                                dosya_adi=msg,
                                detayli_rapor=yeni_rapor,
                                ham_icerik=sql_kodu if sql_kodu else "",
                                drive_link="",
                                folder_id=fid,
                            )
                            st.rerun()
        elif q_sql:
            st.info("Eşleşen öğrenci bulunamadı.")

    # ----------------------------------------------------
    # MODÜL 3: POWER BI
    # ----------------------------------------------------
    elif secilen_modul == "Power BI":
        st.title("📊 Power BI Proje Değerlendirme")
        st.caption(
            "Power BI veri modeli (Star Schema), DAX ölçüleri ve görsel tasarım"
            " analizi."
        )

        PBI_ROOT_ID = st.secrets.get("pbi_folder_id", "").strip()
        pbi_records = load_module_records("pbi")

        if is_admin and service:
            if st.sidebar.button(
                "🚀 Power BI Projelerini Tara ve Puanla", key="btn_scan_pbi"
            ):
                if not PBI_ROOT_ID:
                    st.sidebar.error(
                        "❌ secrets.toml dosyasında 'pbi_folder_id' tanımlanmamış!"
                    )
                else:
                    folders = list_pbi_student_folders(service, PBI_ROOT_ID)
                    total = len(folders)
                    if total == 0:
                        st.sidebar.warning("Drive klasöründe öğrenci klasörü bulunamadı.")
                    else:
                        pbar = st.sidebar.progress(0)
                        st_text = st.sidebar.empty()
                        atlanansayisi, taranansayisi = 0, 0

                        for idx, (s_name, f_id) in enumerate(folders.items(), start=1):
                            mevcut_puan = pbi_records.get(s_name, {}).get("puan", "")
                            if (
                                re.match(r"^\d+/100$", str(mevcut_puan))
                                and mevcut_puan != "0/100"
                            ):
                                atlanansayisi += 1
                                pbar.progress(idx / total)
                                continue

                            taranansayisi += 1
                            st_text.text(f"[{idx}/{total}] {s_name} inceleniyor...")
                            ozet, msg, drive_link = get_pbi_file_from_student_folder(
                                service, f_id
                            )

                            if ozet:
                                try:
                                    report = evaluate_student_pbi(ozet)
                                    puan = temiz_puan_ayikla_100(report)
                                except Exception as e:
                                    report, puan = f"⚠️ Değerlendirme Hatası: {str(e)}", "0/100"
                            else:
                                report, puan = f"Dosya durumu: {msg}", "Ödev Yok"

                            upsert_student_record(
                                modul="pbi",
                                ogrenci_adi=s_name,
                                puan=puan,
                                dosya_adi=msg,
                                detayli_rapor=report,
                                ham_icerik=ozet if ozet else "",
                                drive_link=drive_link or "",
                                folder_id=f_id,
                            )
                            pbar.progress(idx / total)

                        st_text.empty()
                        pbar.empty()
                        st.sidebar.success(
                            f"🎉 Tamamlandı ({atlanansayisi} korundu, {taranansayisi} tarandı)!"
                        )
                        st.rerun()

        render_export_buttons(pbi_records, "Power BI", "tum_ogrenci_pbi_puanlari", "pbi")

        # Power BI Sorgulama ve Yeniden Puanlama
        st.subheader("🔍 Öğrenci Detaylı Power BI Raporu Sorgula")
        q_pbi = st.text_input(
            "Öğrencinin Adını Yazın:", "", key="search_pbi_student"
        )
        matched_pbi = [s for s in pbi_records.keys() if q_pbi.lower() in s.lower()]

        if q_pbi and matched_pbi:
            sel_pbi = st.selectbox(
                "Eşleşen Öğrenciler:", matched_pbi, key="select_pbi_student"
            )
            s_info = pbi_records.get(sel_pbi, {})
            puan = s_info.get("puan", "-")

            st.success(f"✅ Rapor Hazır (Dosya: {s_info.get('dosya_adi', '-')})")
            col_a, col_b = st.columns(2)
            col_a.info(f"**Öğrenci:** {sel_pbi}")
            col_b.info(f"**Puan:** {puan}")

            if is_admin and service:
                if st.button(
                    f"🔄 {sel_pbi} İçin Power BI Projesini Yeniden Değerlendir",
                    key="btn_recalc_pbi",
                ):
                    with st.spinner(
                        f"{sel_pbi} için Power BI dosyası yeniden inceleniyor..."
                    ):
                        f_id = s_info.get("folder_id")
                        if not f_id:
                            if not PBI_ROOT_ID:
                                st.error(
                                    "❌ secrets.toml dosyasında 'pbi_folder_id' tanımlanmamış!"
                                )
                            else:
                                folders = list_pbi_student_folders(service, PBI_ROOT_ID)
                                f_id = folders.get(sel_pbi)

                        if f_id:
                            ozet, msg, drive_link = get_pbi_file_from_student_folder(
                                service, f_id
                            )
                            if ozet:
                                yeni_rapor = evaluate_student_pbi(ozet)
                                yeni_puan = temiz_puan_ayikla_100(yeni_rapor)
                                upsert_student_record(
                                    modul="pbi",
                                    ogrenci_adi=sel_pbi,
                                    puan=yeni_puan,
                                    dosya_adi=msg,
                                    detayli_rapor=yeni_rapor,
                                    ham_icerik=ozet,
                                    drive_link=drive_link or "",
                                    folder_id=f_id,
                                )
                                st.success(f"🎉 Rapor Güncellendi! Yeni Puan: {yeni_puan}")
                                st.rerun()
                            else:
                                st.error(f"Dosya okunamadı: {msg}")
                        elif PBI_ROOT_ID:
                            st.error("Öğrencinin Drive klasör ID'sine ulaşılamadı.")

            st.markdown("### 📝 Detaylı Değerlendirme Raporu")
            st.markdown(s_info.get("detayli_rapor", "Rapor metni bulunamadı."))

            st.markdown("---")
            col_btn, _ = st.columns([2, 3])
            if s_info.get("drive_link"):
                with col_btn:
                    st.link_button(
                        "📂 Orijinal Power BI Dosyasını Drive'da Aç",
                        s_info.get("drive_link"),
                    )

            if s_info.get("ham_icerik"):
                with st.expander(
                    "📊 Öğrencinin Veri Modeli ve Dashboard Yapısını Gör", expanded=True
                ):
                    st.code(s_info.get("ham_icerik"), language="yaml")
        elif q_pbi:
            st.info("Eşleşen öğrenci bulunamadı.")

    # ----------------------------------------------------
    # MODÜL 4: MACHINE LEARNING (PYTHON)
    # ----------------------------------------------------
    elif secilen_modul == "Machine Learning (Python)":
        st.title("🧠 Machine Learning Pipeline Değerlendirme")
        st.caption(
            "Python (.py) ve Jupyter Notebook (.ipynb) üzerinden EDA, Feature"
            " Engineering ve model pipeline analizi."
        )

        ML_ROOT_ID = st.secrets.get("ml_folder_id", "").strip()
        ml_records = load_module_records("ml")

        if is_admin and service:
            if st.sidebar.button(
                "🚀 ML Projelerini Tara ve Puanla", key="btn_scan_ml"
            ):
                if not ML_ROOT_ID:
                    st.sidebar.error(
                        "❌ secrets.toml dosyasında 'ml_folder_id' tanımlanmamış!"
                    )
                else:
                    folders = list_ml_student_folders(service, ML_ROOT_ID)
                    total = len(folders)
                    if total == 0:
                        st.sidebar.warning("Drive klasöründe öğrenci klasörü bulunamadı.")
                    else:
                        pbar = st.sidebar.progress(0)
                        st_text = st.sidebar.empty()
                        atlanansayisi, taranansayisi = 0, 0

                        for idx, (s_name, f_id) in enumerate(folders.items(), start=1):
                            mevcut_puan = ml_records.get(s_name, {}).get("puan", "")
                            if (
                                re.match(r"^\d+/100$", str(mevcut_puan))
                                and mevcut_puan != "0/100"
                            ):
                                atlanansayisi += 1
                                pbar.progress(idx / total)
                                continue

                            taranansayisi += 1
                            st_text.text(f"[{idx}/{total}] {s_name} inceleniyor...")
                            kod, msg, drive_link = get_ml_file_from_student_folder(
                                service, f_id
                            )

                            if kod:
                                try:
                                    report = evaluate_student_ml(kod)
                                    puan = temiz_puan_ayikla_100(report)
                                except Exception as e:
                                    report, puan = f"⚠️ Değerlendirme Hatası: {str(e)}", "0/100"
                            else:
                                report, puan = f"Dosya durumu: {msg}", "Ödev Yok"

                            upsert_student_record(
                                modul="ml",
                                ogrenci_adi=s_name,
                                puan=puan,
                                dosya_adi=msg,
                                detayli_rapor=report,
                                ham_icerik=kod if kod else "",
                                drive_link=drive_link or "",
                                folder_id=f_id,
                            )
                            pbar.progress(idx / total)

                        st_text.empty()
                        pbar.empty()
                        st.sidebar.success(
                            f"🎉 Tamamlandı ({atlanansayisi} korundu, {taranansayisi}"
                            " tarandı)!"
                        )
                        st.rerun()

        render_export_buttons(ml_records, "ML", "tum_ogrenci_ml_puanlari", "ml")

        # ML Sorgulama ve Yeniden Puanlama
        st.subheader("🔍 Öğrenci Detaylı ML Raporu Sorgula")
        q_ml = st.text_input("Öğrencinin Adını Yazın:", "", key="search_ml_student")
        matched_ml = [s for s in ml_records.keys() if q_ml.lower() in s.lower()]

        if q_ml and matched_ml:
            sel_ml = st.selectbox(
                "Eşleşen Öğrenciler:", matched_ml, key="select_ml_student"
            )
            s_info = ml_records.get(sel_ml, {})
            puan = s_info.get("puan", "-")

            st.success(f"✅ Rapor Hazır (Dosya: {s_info.get('dosya_adi', '-')})")
            col_a, col_b = st.columns(2)
            col_a.info(f"**Öğrenci:** {sel_ml}")
            col_b.info(f"**Puan:** {puan}")

            if is_admin and service:
                if st.button(
                    f"🔄 {sel_ml} İçin ML Pipeline'ını Yeniden Değerlendir",
                    key="btn_recalc_ml",
                ):
                    with st.spinner(f"{sel_ml} için Python kodu yeniden inceleniyor..."):
                        f_id = s_info.get("folder_id")
                        if not f_id:
                            if not ML_ROOT_ID:
                                st.error(
                                    "❌ secrets.toml dosyasında 'ml_folder_id' tanımlanmamış!"
                                )
                            else:
                                folders = list_ml_student_folders(service, ML_ROOT_ID)
                                f_id = folders.get(sel_ml)

                        if f_id:
                            kod, msg, drive_link = get_ml_file_from_student_folder(
                                service, f_id
                            )
                            if kod:
                                yeni_rapor = evaluate_student_ml(kod)
                                yeni_puan = temiz_puan_ayikla_100(yeni_rapor)
                                upsert_student_record(
                                    modul="ml",
                                    ogrenci_adi=sel_ml,
                                    puan=yeni_puan,
                                    dosya_adi=msg,
                                    detayli_rapor=yeni_rapor,
                                    ham_icerik=kod,
                                    drive_link=drive_link or "",
                                    folder_id=f_id,
                                )
                                st.success(f"🎉 Rapor Güncellendi! Yeni Puan: {yeni_puan}")
                                st.rerun()
                            else:
                                st.error(f"Dosya okunamadı: {msg}")
                        elif ML_ROOT_ID:
                            st.error("Öğrencinin Drive klasör ID'sine ulaşılamadı.")

            st.markdown("### 📝 Detaylı Değerlendirme Raporu")
            st.markdown(s_info.get("detayli_rapor", "Rapor metni bulunamadı."))

            st.markdown("---")
            col_btn, _ = st.columns([2, 3])
            if s_info.get("drive_link"):
                with col_btn:
                    st.link_button(
                        "📂 Orijinal Notebook / Python Dosyasını Drive'da Aç",
                        s_info.get("drive_link"),
                    )

            if s_info.get("ham_icerik"):
                with st.expander(
                    "🐍 Öğrencinin Python Pipeline / Notebook Kodunu Gör", expanded=True
                ):
                    st.code(s_info.get("ham_icerik"), language="python")
        elif q_ml:
            st.info("Eşleşen öğrenci bulunamadı.")