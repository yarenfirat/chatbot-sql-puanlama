from collections import Counter
import io
import json
import zipfile
from googleapiclient.http import MediaIoBaseDownload


def list_pbi_student_folders(service, pbi_root_id):
    """Google Drive'daki Power BI ana klasörünün altındaki tüm öğrenci klasörlerini listeler."""
    try:
        query = (
            f"'{pbi_root_id}' in parents and "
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


def _decode_pbi_json(raw_bytes):
    """Power BI iç JSON dosyalarını (genellikle UTF-16-LE) güvenli biçimde çözer."""
    for enc in ("utf-16-le", "utf-8-sig", "utf-8"):
        try:
            text = raw_bytes.decode(enc)
            return json.loads(text)
        except Exception:
            continue
    return None


def _extract_visual_title(single_visual):
    """Görselin özel başlığı varsa metnini döndürür."""
    try:
        titles = single_visual.get("vcObjects", {}).get("title", [])
        for t in titles:
            expr = t.get("properties", {}).get("text", {}).get("expr", {})
            val = expr.get("Literal", {}).get("Value", "")
            if val:
                return val.strip("'\" ")
    except Exception:
        pass
    return ""


def _parse_prototype_query(pq, tables_used, measures_used, columns_used):
    """Visual içindeki prototypeQuery yapısından tablo, DAX ölçüsü ve sütun adlarını ayıklar."""
    if not isinstance(pq, dict):
        return

    alias_to_entity = {}
    for src in pq.get("From", []):
        if isinstance(src, dict) and src.get("Entity"):
            entity = str(src["Entity"])
            tables_used.add(entity)
            if src.get("Name"):
                alias_to_entity[src["Name"]] = entity

    for sel in pq.get("Select", []):
        if not isinstance(sel, dict):
            continue

        # Özel DAX Ölçüsü (Measure)
        if "Measure" in sel and isinstance(sel["Measure"], dict):
            prop = sel["Measure"].get("Property")
            src_alias = (
                sel["Measure"]
                .get("Expression", {})
                .get("SourceRef", {})
                .get("Source")
            )
            tbl = alias_to_entity.get(src_alias, "")
            if prop:
                measures_used.add(f"{tbl}.{prop}" if tbl else str(prop))

        # Doğrudan Sütun
        elif "Column" in sel and isinstance(sel["Column"], dict):
            prop = sel["Column"].get("Property")
            src_alias = (
                sel["Column"]
                .get("Expression", {})
                .get("SourceRef", {})
                .get("Source")
            )
            tbl = alias_to_entity.get(src_alias, "")
            if prop:
                columns_used.add(f"{tbl}.{prop}" if tbl else str(prop))

        # Toplama (Aggregation) içindeki Sütun
        elif "Aggregation" in sel and isinstance(sel["Aggregation"], dict):
            col_node = sel["Aggregation"].get("Expression", {}).get("Column", {})
            if isinstance(col_node, dict) and col_node.get("Property"):
                src_alias = (
                    col_node.get("Expression", {})
                    .get("SourceRef", {})
                    .get("Source")
                )
                tbl = alias_to_entity.get(src_alias, "")
                columns_used.add(
                    f"{tbl}.{col_node['Property']}"
                    if tbl
                    else str(col_node["Property"])
                )


def parse_pbix_content(raw_bytes):
    """.pbix (ZIP) dosyasını açarak sayfa mimarisi, görseller, sorgulanan tablolar ve DAX ölçülerini çıkarır."""
    summary_lines = ["DOSYA TİPİ: Power BI (.pbix)"]
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as z:
            file_list = z.namelist()

            tables_used = set()
            measures_used = set()
            columns_used = set()
            all_visual_types = Counter()
            slicer_count = 0
            nav_button_count = 0
            filtered_visuals = 0

            # 1. Rapor Görsel, Sayfa ve Sorgu Yapısı (Report/Layout)
            layout_files = [
                f for f in file_list if f.lower().endswith("report/layout") or f.lower() == "layout"
            ]
            if not layout_files:
                layout_files = [f for f in file_list if "layout" in f.lower()]

            if layout_files:
                layout_data = _decode_pbi_json(z.read(layout_files[0]))
                if layout_data:
                    # Rapor seviyesi filtreler ve yer imleri (bookmarks)
                    report_filters = layout_data.get("filters")
                    if report_filters and report_filters != "[]":
                        summary_lines.append("📌 Rapor Seviyesi Filtre: Mevcut")

                    try:
                        rep_cfg = json.loads(layout_data.get("config", "{}"))
                        bookmarks = rep_cfg.get("bookmarks", [])
                        if bookmarks:
                            summary_lines.append(
                                f"📌 Yer İmi (Bookmark) Sayısı: {len(bookmarks)}"
                            )
                    except Exception:
                        pass

                    pages = layout_data.get("sections", [])
                    summary_lines.append(f"📌 Toplam Sayfa Sayısı: {len(pages)}")

                    for idx, page in enumerate(pages, 1):
                        page_name = page.get("displayName", f"Sayfa {idx}")
                        visuals = page.get("visualContainers", [])
                        page_visual_types = []
                        page_titles = []
                        page_has_filter = bool(
                            page.get("filters") and page.get("filters") != "[]"
                        )

                        for v in visuals:
                            if v.get("filters") and v.get("filters") != "[]":
                                filtered_visuals += 1

                            try:
                                cfg = json.loads(v.get("config", "{}"))
                            except Exception:
                                continue

                            sv = cfg.get("singleVisual", {})
                            if not sv:
                                continue

                            v_type = sv.get("visualType", "Bilinmeyen Görsel")
                            page_visual_types.append(v_type)
                            all_visual_types[v_type] += 1

                            v_low = v_type.lower()
                            if "slicer" in v_low:
                                slicer_count += 1
                            if any(
                                k in v_low
                                for k in ["button", "navigator", "bookmark"]
                            ):
                                nav_button_count += 1

                            title_txt = _extract_visual_title(sv)
                            if title_txt and title_txt not in page_titles:
                                page_titles.append(title_txt[:60])

                            # Görselin kullandığı tablo / measure / sütunları ayıkla
                            _parse_prototype_query(
                                sv.get("prototypeQuery"),
                                tables_used,
                                measures_used,
                                columns_used,
                            )

                        summary_lines.append(f"\n--- SAYFA {idx}: [{page_name}] ---")
                        summary_lines.append(
                            f"Görsel Sayısı: {len(visuals)} | Sayfa Filtresi: {'Var' if page_has_filter else 'Yok'}"
                        )
                        if page_visual_types:
                            counts = Counter(page_visual_types)
                            summary_lines.append(
                                f"Görsel Dağılımı: {dict(counts.most_common(10))}"
                            )
                        if page_titles:
                            summary_lines.append(
                                f"Görsel Başlıkları: {', '.join(page_titles[:10])}"
                            )
                else:
                    summary_lines.append(
                        "Report/Layout bulundu ancak JSON yapısı çözümlenemedi."
                    )

            # Genel Özet (Layout sorgularından çıkarılan veri modeli kanıtları)
            summary_lines.append("\n" + "=" * 45)
            summary_lines.append("📊 RAPOR GENEL ANALİZ ÖZETİ (Layout Sorgularından):")
            summary_lines.append(
                f"• Toplam Görsel Çeşidi ({len(all_visual_types)} tür): {dict(all_visual_types.most_common(12))}"
            )
            summary_lines.append(
                f"• İnteraktivite: {slicer_count} Dilimleyici (Slicer), "
                f"{nav_button_count} Buton/Navigasyon, {filtered_visuals} Filtreli Görsel"
            )
            summary_lines.append(
                f"• Görsellerde Kullanılan Tablolar ({len(tables_used)} adet): "
                f"{', '.join(sorted(tables_used)[:20]) if tables_used else 'Tespit edilemedi'}"
            )
            summary_lines.append(
                f"• Görsellerde Kullanılan DAX Ölçüleri / Measures ({len(measures_used)} adet): "
                f"{', '.join(sorted(measures_used)[:25]) if measures_used else 'Özel Measure tespit edilemedi'}"
            )
            if columns_used:
                summary_lines.append(
                    f"• Örnek Kullanılan Sütunlar ({len(columns_used)} adet): "
                    f"{', '.join(sorted(columns_used)[:20])}"
                )

            # 2. Varsa Açık Veri Modeli Şeması (DataModelSchema - genelde .pbit içinde bulunur)
            schema_files = [f for f in file_list if "datamodelschema" in f.lower()]
            if schema_files:
                schema_data = _decode_pbi_json(z.read(schema_files[0]))
                if schema_data:
                    model = schema_data.get("model", {})
                    tables = model.get("tables", [])
                    relationships = model.get("relationships", [])

                    summary_lines.append("\n" + "=" * 45)
                    summary_lines.append(
                        f"📌 AÇIK VERİ MODELİ (DataModelSchema): {len(tables)} tablo, {len(relationships)} ilişki"
                    )
                    if relationships:
                        rel_list = [
                            f"{r.get('fromTable')}.{r.get('fromColumn')} -> {r.get('toTable')}.{r.get('toColumn')}"
                            for r in relationships[:15]
                        ]
                        summary_lines.append("• İlişkiler: " + " | ".join(rel_list))

                    schema_measures = []
                    for t in tables:
                        for m in t.get("measures", []):
                            m_name = m.get("name")
                            m_expr = m.get("expression")
                            if isinstance(m_expr, list):
                                m_expr = " ".join(str(x) for x in m_expr)
                            if m_name:
                                schema_measures.append(
                                    f"{m_name} = {str(m_expr).strip()[:100]}"
                                )
                    if schema_measures:
                        summary_lines.append(
                            f"• Şemadaki DAX Formülleri ({len(schema_measures)} adet):"
                        )
                        for sm in schema_measures[:12]:
                            summary_lines.append(f"  - {sm}")
            else:
                summary_lines.append(
                    "\nℹ️ Not: Standart .pbix dosyasında veri modeli sıkıştırılmış binary (DataModel) "
                    "tutulduğu için tablo ilişkileri ve DAX formül kodları dışarıdan okunamaz; "
                    "yukarıdaki tablo ve Measure listesi görsel sorgularından doğrulanmıştır."
                )

        full_text = "\n".join(summary_lines)
        if len(full_text) > 25000:
            full_text = full_text[:25000] + "\n\n[... Özet uzunluk sınırı nedeniyle kırpıldı ...]"
        return full_text

    except Exception as e:
        return f"Power BI (.pbix) dosyası açılırken hata: {str(e)}"


def parse_pdf_content(raw_bytes, file_name):
    """PDF olarak teslim edilen Power BI raporlarından sayfa sayısı ve metin/KPI içeriklerini çıkarır."""
    lines = [f"DOSYA TİPİ: Power BI PDF Raporu ({file_name})"]
    try:
        try:
            from pypdf import PdfReader
        except ImportError:
            from PyPDF2 import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        total_pages = len(reader.pages)
        lines.append(f"📌 Toplam PDF Sayfa Sayısı: {total_pages}\n")

        extracted_any = False
        for idx, page in enumerate(reader.pages[:12], 1):
            txt = (page.extract_text() or "").strip()
            lines.append(f"--- PDF SAYFA {idx} ---")
            if txt:
                extracted_any = True
                lines.append(txt[:1800])
            else:
                lines.append("(Bu sayfada seçilebilir metin bulunamadı; görsel tabanlı olabilir.)")
            lines.append("")

        if not extracted_any:
            lines.append(
                "⚠️ PDF içinden metin okunamadı (ekran görüntüsü olarak kaydedilmiş olabilir). "
                "Drive bağlantısı üzerinden gözle kontrol gereklidir."
            )
    except ImportError:
        lines.append(
            "⚠️ PDF metin okuması için 'pypdf' kütüphanesi kurulu değil. "
            "Lütfen requirements.txt dosyasına 'pypdf' ekleyin."
        )
    except Exception as e:
        lines.append(f"PDF okuma hatası: {str(e)}")

    lines.append(
        "\nℹ️ Not: PDF tesliminde arka plandaki DAX formülleri, veri modeli ilişkileri ve "
        "etkileşimli slicer/filtre davranışı doğrudan doğrulanamaz."
    )
    return "\n".join(lines)


def get_pbi_file_from_student_folder(service, student_folder_id):
    """Öğrenci klasöründen en güncel .pbix (yoksa .pdf) dosyasını indirir ve analiz özetini döndürür."""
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

        pbix_file = None
        pdf_file = None
        for f in files:
            name_lower = f["name"].lower()
            mime = f.get("mimeType", "")

            if mime.startswith("application/vnd.google-apps"):
                continue

            if name_lower.endswith(".pbix") and pbix_file is None:
                pbix_file = f
            elif name_lower.endswith(".pdf") and pdf_file is None:
                pdf_file = f

        # Öncelik daima en güncel .pbix dosyasında; yoksa .pdf alınır
        target_file = pbix_file or pdf_file
        if not target_file:
            return (
                None,
                "Klasörde .pbix veya .pdf uzantılı proje dosyası bulunamadı.",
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

        raw_bytes = fh.getvalue()
        if file_name.lower().endswith(".pbix"):
            pbi_summary = parse_pbix_content(raw_bytes)
        else:
            pbi_summary = parse_pdf_content(raw_bytes, file_name)

        return pbi_summary, file_name, drive_link

    except Exception as e:
        return None, f"Power BI dosyası indirme hatası: {str(e)}", None