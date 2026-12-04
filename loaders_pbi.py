import io
import json
import os
import zipfile
from dotenv import load_dotenv
from googleapiclient.http import MediaIoBaseDownload
from pypdf import PdfReader
import streamlit as st

from loaders_sql import get_oauth_drive_service

load_dotenv()


def get_pbi_root_folder_id():
    """secrets.toml veya .env üzerinden Power BI ana klasör ID'sini okur."""
    folder_id = (
        st.secrets.get("pbi_folder_id")
        or os.getenv("pbi_folder_id")
        or os.getenv("PBI_FOLDER_ID")
    )
    if not folder_id:
        raise ValueError(
            "pbi_folder_id bulunamadı! Lütfen secrets.toml veya .env dosyasına"
            " ekleyin."
        )
    return str(folder_id).strip()


def list_pbi_student_folders():
    """Power BI ana klasörü altındaki tüm öğrenci klasörlerini döndürür."""
    service = get_oauth_drive_service()
    root_id = get_pbi_root_folder_id()

    student_map = {}
    page_token = None
    query = (
        f"'{root_id}' in parents and mimeType = "
        "'application/vnd.google-apps.folder' and trashed = false"
    )

    while True:
        response = (
            service.files()
            .list(
                q=query,
                spaces="drive",
                fields="nextPageToken, files(id, name)",
                pageSize=200,
                pageToken=page_token,
            )
            .execute()
        )
        for item in response.get("files", []):
            name = item.get("name", "").strip()
            if name:
                student_map[name] = item["id"]

        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return dict(sorted(student_map.items(), key=lambda x: x[0].lower()))


def _download_drive_file_bytes(service, file_id):
    """Google Drive üzerindeki ikili dosyayı (bytes) belleğe indirir."""
    request = service.files().get_media(fileId=file_id)
    fh = io.BytesIO()
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    fh.seek(0)
    return fh.read()


def _extract_dax_and_schema(pbix_zip):
    """DataModelSchema veya DiagramLayout içinden tablo ve DAX ölçüsü ipuçlarını çıkarır."""
    findings = []
    namelist = pbix_zip.namelist()

    for candidate in ("DataModelSchema", "DiagramLayout"):
        if candidate not in namelist:
            continue
        raw = pbix_zip.read(candidate)
        text = None
        for enc in ("utf-16-le", "utf-8-sig", "utf-8", "latin-1"):
            try:
                decoded = raw.decode(enc)
                if "{" in decoded:
                    text = decoded
                    break
            except Exception:
                continue
        if not text:
            continue

        try:
            data = json.loads(text)
            if candidate == "DataModelSchema":
                tables = data.get("model", {}).get("tables", [])
                for tbl in tables:
                    t_name = tbl.get("name", "")
                    if t_name.startswith("DateTableTemplate") or t_name.startswith("LocalDateTable"):
                        continue
                    cols = [c.get("name") for c in tbl.get("columns", []) if c.get("name")]
                    measures = tbl.get("measures", [])
                    findings.append(f"Tablo: {t_name} (Sütun sayısı: {len(cols)})")
                    for m in measures[:25]:
                        m_name = m.get("name", "")
                        expr = m.get("expression", "")
                        if isinstance(expr, list):
                            expr = " ".join(str(x) for x in expr)
                        expr_clean = " ".join(str(expr).split())
                        findings.append(f"  - DAX Measure [{m_name}]: {expr_clean[:220]}")
        except Exception:
            pass

    return findings


def _extract_visual_fields(config_dict):
    """Bir Power BI görselinin config JSON'ından türünü ve kullanılan alanları çıkarır."""
    single_visual = config_dict.get("singleVisual", {})
    visual_type = single_visual.get("visualType", "unknown")
    projections = single_visual.get("projections", {})

    fields = []
    for role, items in projections.items():
        if not isinstance(items, list):
            continue
        for item in items:
            q_ref = item.get("queryRef")
            if q_ref:
                fields.append(f"{role}: {q_ref}")

    title_text = ""
    vc_objects = single_visual.get("vcObjects", {})
    titles = vc_objects.get("title", [])
    if isinstance(titles, list) and titles:
        expr = (
            titles[0]
            .get("properties", {})
            .get("text", {})
            .get("expr", {})
            .get("Literal", {})
            .get("Value", "")
        )
        if expr:
            title_text = str(expr).strip("'\"")

    return visual_type, title_text, fields


def parse_pbix_content(raw_bytes, file_name):
    """.pbix arşivinin içindeki Report/Layout ve şema bilgilerini yapısal metne dönüştürür."""
    lines = [f"DOSYA TİPİ: Power BI (.pbix) — {file_name}"]

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            namelist = zf.namelist()
            lines.append(f"Arşiv İçeriği: {', '.join(namelist[:20])}")

            if "Report/Layout" not in namelist:
                lines.append("UYARI: Report/Layout bileşeni arşiv içinde bulunamadı.")
                return "\n".join(lines)

            layout_raw = zf.read("Report/Layout")
            layout_json = None
            for enc in ("utf-16-le", "utf-8-sig", "utf-8", "latin-1"):
                try:
                    decoded = layout_raw.decode(enc)
                    layout_json = json.loads(decoded)
                    break
                except Exception:
                    continue

            if not layout_json:
                lines.append("UYARI: Report/Layout JSON olarak çözümlenemedi.")
                return "\n".join(lines)

            sections = layout_json.get("sections", [])
            lines.append(f"Toplam Rapor Sayfası Sayısı: {len(sections)}\n")

            all_visual_types = set()
            all_query_refs = set()
            slicer_count = 0

            for idx, sec in enumerate(sections, start=1):
                sec_name = sec.get("displayName") or sec.get("name") or f"Sayfa {idx}"
                containers = sec.get("visualContainers", [])
                lines.append(f"--- SAYFA {idx}: {sec_name} (Bileşen Sayısı: {len(containers)}) ---")

                for vc in containers:
                    cfg_raw = vc.get("config")
                    if not cfg_raw:
                        continue
                    try:
                        cfg = json.loads(cfg_raw) if isinstance(cfg_raw, str) else cfg_raw
                    except Exception:
                        continue

                    v_type, v_title, v_fields = _extract_visual_fields(cfg)
                    if v_type == "unknown":
                        continue

                    all_visual_types.add(v_type)
                    if v_type == "slicer":
                        slicer_count += 1
                    for f in v_fields:
                        all_query_refs.add(f.split(": ", 1)[-1])

                    title_part = f" | Başlık: '{v_title}'" if v_title else ""
                    fields_part = f" | Alanlar: {', '.join(v_fields[:8])}" if v_fields else ""
                    lines.append(f"  * Görsel Türü: {v_type}{title_part}{fields_part}")

            lines.append("\n=== GENEL ÖZET İSTATİSTİKLERİ ===")
            lines.append(f"- Kullanılan Farklı Görsel Türleri ({len(all_visual_types)}): {', '.join(sorted(all_visual_types))}")
            lines.append(f"- Toplam Dilimleyici (Slicer) Sayısı: {slicer_count}")
            lines.append(f"- Sorgulanan Tablo/Sütun/Measure Referansları ({len(all_query_refs)}): {', '.join(sorted(all_query_refs)[:40])}")

            schema_lines = _extract_dax_and_schema(zf)
            if schema_lines:
                lines.append("\n=== VERİ MODELİ VE DAX ÖLÇÜLERİ ===")
                lines.extend(schema_lines[:60])

    except zipfile.BadZipFile:
        lines.append("HATA: Dosya geçerli bir .pbix (ZIP) arşivi değil.")
    except Exception as e:
        lines.append(f"HATA: .pbix ayrıştırılırken beklenmeyen hata: {str(e)}")

    return "\n".join(lines)[:45000]


def parse_pdf_content(raw_bytes, file_name):
    """PDF olarak teslim edilen Power BI raporlarından sayfa sayısını ve metinleri çıkarır."""
    lines = [f"DOSYA TİPİ: Power BI PDF Raporu ({file_name})"]
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        total_pages = len(reader.pages)
        lines.append(f"Toplam PDF Sayfa Sayısı: {total_pages}\n")

        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            lines.append(f"--- SAYFA {idx} ---")
            lines.append(txt[:4000] if txt else "(Bu sayfada metin katmanı bulunamadı / görsel ağırlıklı sayfa)")
    except Exception as e:
        lines.append(f"HATA: PDF dosyası okunurken hata oluştu: {str(e)}")

    return "\n".join(lines)[:45000]


def get_pbi_file_from_student_folder(folder_id, student_name):
    """Öğrencinin klasöründeki .pbix veya .pdf dosyasını bulur ve özetini döndürür."""
    service = get_oauth_drive_service()
    query = f"'{folder_id}' in parents and trashed = false"
    response = (
        service.files()
        .list(
            q=query,
            spaces="drive",
            fields="files(id, name, mimeType, modifiedTime)",
            orderBy="modifiedTime desc",
            pageSize=50,
        )
        .execute()
    )
    files = response.get("files", [])

    pbix_files = [f for f in files if f["name"].lower().endswith(".pbix")]
    pdf_files = [f for f in files if f["name"].lower().endswith(".pdf")]

    target_file = None
    if pbix_files:
        target_file = pbix_files[0]
    elif pdf_files:
        target_file = pdf_files[0]

    if not target_file:
        return None, None, None

    file_id = target_file["id"]
    file_name = target_file["name"]
    drive_link = f"https://drive.google.com/file/d/{file_id}/view"
    raw_bytes = _download_drive_file_bytes(service, file_id)

    if file_name.lower().endswith(".pbix"):
        parsed_text = parse_pbix_content(raw_bytes, file_name)
    else:
        parsed_text = parse_pdf_content(raw_bytes, file_name)

    header = f"ÖĞRENCİ: {student_name}\nDOSYA: {file_name}\n\n"
    return header + parsed_text, file_name, drive_link