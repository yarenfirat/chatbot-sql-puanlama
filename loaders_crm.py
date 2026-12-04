import io
import zipfile
import xml.etree.ElementTree as ET
import pandas as pd
from googleapiclient.http import MediaIoBaseDownload


def list_crm_student_folders(service, crm_root_id):
    """Google Drive'daki CRM ana klasörünün altındaki tüm öğrenci klasörlerini listeler."""
    try:
        query = (
            f"'{crm_root_id}' in parents and "
            "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        )
        folders = {}
        page_token = None

        while True:
            response = (
                service.files()
                .list(
                    q=query,
                    spaces="drive",
                    fields="nextPageToken, files(id, name)",
                    pageSize=100,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                    pageToken=page_token,
                )
                .execute()
            )

            for folder in response.get("files", []):
                folders[folder["name"]] = folder["id"]

            page_token = response.get("nextPageToken")
            if not page_token:
                break

        return dict(sorted(folders.items()))
    except Exception:
        return {}


def _extract_xlsx_textboxes(raw_bytes):
    """Excel (.xlsx) içindeki Metin Kutularında (TextBox/Shape) yazılı yorum ve aksiyonları ayıklar."""
    texts = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as z:
            drawing_files = [
                f for f in z.namelist()
                if f.startswith("xl/drawings/") and f.endswith(".xml")
            ]
            for d_file in drawing_files:
                root = ET.fromstring(z.read(d_file))
                # Tüm metin düğümlerini (<a:t>) paragraf bazlı topla
                paragraphs = []
                for elem in root.iter():
                    if elem.tag.endswith("}p") or elem.tag == "p":
                        p_texts = [
                            t.text for t in elem.iter()
                            if (t.tag.endswith("}t") or t.tag == "t") and t.text
                        ]
                        line = "".join(p_texts).strip()
                        if line:
                            paragraphs.append(line)
                if paragraphs:
                    texts.append("\n".join(paragraphs))
    except Exception:
        pass
    return texts


def _check_xlsx_formulas(raw_bytes):
    """Çalışma kitabında Excel formülü (=) kullanılıp kullanılmadığını kontrol eder."""
    try:
        import openpyxl

        wb = openpyxl.load_workbook(
            io.BytesIO(raw_bytes), data_only=False, read_only=True
        )
        formula_samples = []
        formula_count = 0
        for sheet_name in wb.sheetnames[:8]:
            ws = wb[sheet_name]
            for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if row_idx > 150:
                    break
                for val in row:
                    if isinstance(val, str) and val.startswith("="):
                        formula_count += 1
                        if len(formula_samples) < 6 and val not in formula_samples:
                            formula_samples.append(f"[{sheet_name}] {val[:80]}")
        wb.close()
        return formula_count, formula_samples
    except Exception:
        return None, []


def _find_col(columns, include_keywords, exclude_keywords=None):
    exclude_keywords = exclude_keywords or []
    for col in columns:
        col_low = str(col).strip().lower()
        if any(k in col_low for k in include_keywords):
            if not any(ex in col_low for ex in exclude_keywords):
                return col
    return None


def parse_crm_excel_content(raw_bytes):
    """Öğrencinin Excel dosyasının tamamını okuyup RFM doğrulaması için yapısal özet çıkarır."""
    summary_lines = []
    excel_errors = {"#N/A", "#VALUE!", "#REF!", "#DIV/0!", "#NAME?", "#NUM!", "N/A"}

    try:
        xl = pd.ExcelFile(io.BytesIO(raw_bytes))
        sheet_names = xl.sheet_names
        summary_lines.append(f"Çalışma Kitabı Sayfaları ({len(sheet_names)}): {', '.join(sheet_names)}")

        # Formül kontrolü (.xlsx)
        f_count, f_samples = _check_xlsx_formulas(raw_bytes)
        if f_count is not None:
            summary_lines.append(f"Tespit Edilen Excel Formül Sayısı (ilk 150 satır/sayfa): {f_count}")
            if f_samples:
                summary_lines.append("Örnek Formüller: " + " | ".join(f_samples))
        summary_lines.append("")

        collected_notes = []

        for sheet in sheet_names[:10]:
            try:
                df = xl.parse(sheet)
            except Exception as e:
                summary_lines.append(f"📌 SAYFA: [{sheet}] -> Okuma hatası: {e}\n")
                continue

            # Tamamen boş satır/sütunları temizle
            df_clean = df.dropna(how="all").dropna(axis=1, how="all")
            row_count, col_count = df_clean.shape

            summary_lines.append(f"📌 SAYFA: [{sheet}] | Boyut: {row_count} satır x {col_count} sütun")
            summary_lines.append(f"Sütunlar: {[str(c) for c in df_clean.columns]}")

            if row_count == 0:
                summary_lines.append("Bu sayfa boş.\n" + "=" * 45 + "\n")
                continue

            # Eksik ve Excel hata değerlerini tüm satırlarda say
            null_counts = df_clean.isna().sum()
            null_cols = {str(k): int(v) for k, v in null_counts.items() if v > 0}
            if null_cols:
                summary_lines.append(f"Eksik (NaN) Değer Bulunan Sütunlar: {dict(list(null_cols.items())[:10])}")

            err_count = 0
            for col in df_clean.select_dtypes(include=["object"]).columns:
                vals = df_clean[col].dropna().astype(str).str.strip().str.upper()
                err_count += int(vals.isin(excel_errors).sum())
            if err_count > 0:
                summary_lines.append(f"⚠️ Excel Formül/Eşleştirme Hatası (#N/A, #VALUE! vb.) Sayısı: {err_count}")

            # RFM metrik ve skor kolonlarını tespit et
            cols = list(df_clean.columns)
            r_col = _find_col(cols, ["recency", "yenilik"], ["score", "skor", "puan", "rf", "segment"])
            f_col = _find_col(cols, ["frequency", "sıklık", "siklik"], ["score", "skor", "puan", "rf", "segment"])
            m_col = _find_col(cols, ["monetary", "parasal", "harcama", "ciro"], ["score", "skor", "puan", "rf", "segment"])

            r_score_col = _find_col(cols, ["recency_score", "r_score", "r_skor", "recency skor", "recency score", "r puan"])
            f_score_col = _find_col(cols, ["frequency_score", "f_score", "f_skor", "frequency skor", "frequency score", "f puan"])
            m_score_col = _find_col(cols, ["monetary_score", "m_score", "m_skor", "monetary skor", "monetary score", "m puan"])
            rf_score_col = _find_col(cols, ["rf_score", "rfm_score", "rf_skor", "rfm_skor", "rf score", "rf skor"])
            seg_col = _find_col(cols, ["segment", "kategori"])

            # Sayısal R, F, M temel istatistikleri (negatif/sıfır kontrolü)
            for label, col_name in [("Recency", r_col), ("Frequency", f_col), ("Monetary", m_col)]:
                if col_name is not None:
                    s_num = pd.to_numeric(df_clean[col_name], errors="coerce").dropna()
                    if not s_num.empty:
                        neg_cnt = int((s_num < 0).sum())
                        zero_cnt = int((s_num == 0).sum())
                        summary_lines.append(
                            f"  • {label} ({col_name}): min={s_num.min():.2f}, median={s_num.median():.2f}, "
                            f"max={s_num.max():.2f}, negatif={neg_cnt}, sıfır={zero_cnt}"
                        )

            # Skor → Değer eşleşme doğrulaması (Ters orantı kontrolü için kesin matematiksel kanıt)
            for label, score_c, metric_c in [
                ("R_Score -> Recency (Ters Orantı Kontrolü)", r_score_col, r_col),
                ("F_Score -> Frequency", f_score_col, f_col),
                ("M_Score -> Monetary", m_score_col, m_col),
            ]:
                if score_c is not None and metric_c is not None:
                    tmp = pd.DataFrame({
                        "score": pd.to_numeric(df_clean[score_c], errors="coerce"),
                        "val": pd.to_numeric(df_clean[metric_c], errors="coerce"),
                    }).dropna()
                    if not tmp.empty and tmp["score"].nunique() <= 10:
                        grp = tmp.groupby("score")["val"].agg(["count", "min", "max"]).sort_index()
                        ranges = [
                            f"Skor {int(s)}: [{r['min']:.1f} .. {r['max']:.1f}] (n={int(r['count'])})"
                            for s, r in grp.iterrows()
                        ]
                        summary_lines.append(f"  • {label}: " + " | ".join(ranges))

            if rf_score_col is not None:
                rf_samples = df_clean[rf_score_col].dropna().astype(str).value_counts().head(8).to_dict()
                summary_lines.append(f"  • RF/RFM Skor Örnek Dağılımı ({rf_score_col}): {rf_samples}")

            # Tüm satırlar üzerinden gerçek segment dağılımı ve boş/hatalı segment sayısı
            if seg_col is not None:
                seg_series = df_clean[seg_col]
                seg_na = int(seg_series.isna().sum())
                seg_dist = seg_series.dropna().astype(str).str.strip().value_counts().head(15).to_dict()
                summary_lines.append(f"  • Tüm Satırlar Segment Dağılımı ({seg_col}): {seg_dist}")
                summary_lines.append(f"  • Segment Sütununda Boş (NaN) Kayıt Sayısı: {seg_na}")

            # Uzun metin/aksiyon notlarını tara
            for col in df_clean.select_dtypes(include=["object"]).columns:
                for val in df_clean[col].dropna().astype(str):
                    txt = " ".join(val.split())
                    if len(txt) >= 45 and txt not in collected_notes:
                        collected_notes.append(f"[{sheet}] {txt[:350]}")
                        if len(collected_notes) >= 20:
                            break
                if len(collected_notes) >= 20:
                    break

            # Arayüz önizlemesi için ilk 5 satır
            summary_lines.append("\nÖrnek Veri Satırları (İlk 5 Satır):")
            summary_lines.append(df_clean.head(5).iloc[:, :12].to_string(index=False))
            summary_lines.append("\n" + "=" * 45 + "\n")

        # Hücre içi metin notları ve Excel Metin Kutuları (TextBox)
        textboxes = _extract_xlsx_textboxes(raw_bytes)
        if textboxes:
            summary_lines.append("📝 EXCEL METİN KUTULARINDAN (TEXTBOX) OKUNAN NOTLAR / AKSİYONLAR:")
            for idx, tb in enumerate(textboxes[:10], 1):
                summary_lines.append(f"  [Kutu {idx}]: {tb[:600]}")
            summary_lines.append("")

        if collected_notes:
            summary_lines.append("📝 HÜCRELERDEN TESPİT EDİLEN YORUM / AKSİYON METİNLERİ:")
            for note in collected_notes[:15]:
                summary_lines.append(f"  - {note}")
            summary_lines.append("")

        full_summary = "\n".join(summary_lines)
        if len(full_summary) > 25000:
            full_summary = full_summary[:25000] + "\n\n[... Özet uzunluk sınırı nedeniyle kırpıldı ...]"
        return full_summary

    except Exception as e:
        return f"Excel içerik analizi sırasında hata: {str(e)}"


def get_crm_excel_from_student_folder(service, student_folder_id):
    """Öğrenci klasöründen en güncel .xlsx veya .xls dosyasını indirir ve analiz özetini döndürür."""
    try:
        query = f"'{student_folder_id}' in parents and trashed = false"
        response = (
            service.files()
            .list(
                q=query,
                spaces="drive",
                orderBy="modifiedTime desc",
                fields="files(id, name, mimeType, webViewLink, modifiedTime)",
                pageSize=25,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )

        files = response.get("files", [])
        if not files:
            return None, "Klasör boş.", None

        target_file = None
        for f in files:
            name_lower = f["name"].lower()
            mime = f.get("mimeType", "")

            if mime.startswith("application/vnd.google-apps"):
                continue

            if name_lower.endswith(".xlsx") or name_lower.endswith(".xls"):
                target_file = f
                break

        if not target_file:
            return (
                None,
                "Klasörde .xlsx veya .xls uzantılı ödev dosyası bulunamadı.",
                None,
            )

        file_id = target_file["id"]
        file_name = target_file["name"]
        drive_link = target_file.get(
            "webViewLink", f"https://drive.google.com/file/d/{file_id}/view"
        )

        request = service.files().get_media(fileId=file_id)
        fh = io.BytesIO()
        downloader = MediaIoBaseDownload(fh, request)

        done = False
        while not done:
            status, done = downloader.next_chunk()

        excel_summary = parse_crm_excel_content(fh.getvalue())
        return excel_summary, file_name, drive_link

    except Exception as e:
        return None, f"Excel okuma hatası: {str(e)}", None