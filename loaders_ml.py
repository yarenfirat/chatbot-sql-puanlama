import io
import json
import re
from googleapiclient.http import MediaIoBaseDownload


def list_ml_student_folders(service, ml_root_id):
    """Google Drive'daki Machine Learning ana klasörünün altındaki öğrenci klasörlerini listeler."""
    try:
        query = (
            f"'{ml_root_id}' in parents and "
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


def _strip_ansi(text):
    """Terminal/Traceback renk kodlarını temizler."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _extract_cell_outputs(outputs, max_chars=400):
    """Hücre çıktılarından görsel (base64) verileri atıp yalnızca kısa metin ve hata çıktılarını alır."""
    collected = []
    has_error = False

    for out in outputs or []:
        out_type = out.get("output_type", "")

        if out_type == "stream":
            txt = "".join(out.get("text", []))
            if txt.strip():
                collected.append(txt.strip())

        elif out_type in ("execute_result", "display_data"):
            data = out.get("data", {})
            plain = data.get("text/plain")
            if plain:
                txt = "".join(plain) if isinstance(plain, list) else str(plain)
                # Sadece matplotlib obje referansı ise kalabalık yapma
                if txt.strip() and not txt.strip().startswith("<Figure "):
                    collected.append(txt.strip())

        elif out_type == "error":
            has_error = True
            ename = out.get("ename", "Error")
            evalue = out.get("evalue", "")
            collected.append(f"[HATA] {ename}: {evalue}")

    if not collected:
        return "", has_error

    merged = _strip_ansi("\n".join(collected)).strip()
    if len(merged) > max_chars:
        # Özellikle son satırlar (final skor/hata) önemli olduğu için baş + son kırpması yap
        half = max_chars // 2
        merged = merged[:half].rstrip() + "\n... [çıktı kısaltıldı] ...\n" + merged[-half:].lstrip()

    return merged, has_error


def parse_jupyter_notebook(raw_bytes):
    """Jupyter Notebook (.ipynb) dosyasından kod, markdown ve kısa metin/hata çıktılarını ayıklar."""
    try:
        content_str = raw_bytes.decode("utf-8", errors="ignore")
        nb = json.loads(content_str)
        cells = nb.get("cells", [])

        code_cells = 0
        executed_code_cells = 0
        error_cells = 0
        body_lines = []

        for idx, cell in enumerate(cells, 1):
            cell_type = cell.get("cell_type", "")
            source = "".join(cell.get("source", []))

            if not source.strip():
                continue

            if cell_type == "markdown":
                body_lines.append(f"\n# --- [Hücre {idx} - Markdown / Açıklama] ---")
                body_lines.append(source.strip())

            elif cell_type == "code":
                code_cells += 1
                exec_count = cell.get("execution_count")
                if exec_count is not None:
                    executed_code_cells += 1

                exec_label = f"Çalıştırıldı #{exec_count}" if exec_count is not None else "Çalıştırılmadı"
                body_lines.append(f"\n# --- [Hücre {idx} - Python Kodu ({exec_label})] ---")
                body_lines.append(source.strip())

                out_text, has_err = _extract_cell_outputs(cell.get("outputs", []))
                if has_err:
                    error_cells += 1
                if out_text:
                    body_lines.append(f"# [Hücre {idx} Çıktısı]:\n\"\"\"\n{out_text}\n\"\"\"")

        header_lines = [
            "# DOSYA TİPİ: Jupyter Notebook (.ipynb)",
            f"# Toplam Hücre Sayısı: {len(cells)} | Kod Hücresi: {code_cells} | "
            f"Çalıştırılan: {executed_code_cells} | Hata Veren: {error_cells}",
        ]

        full_text = "\n".join(header_lines + body_lines)

        # Aşırı büyük notebooklarda (çok uzun çıktı/yorum varsa) son kısımdaki modelleme bloklarını koru
        if len(full_text) > 45000:
            full_text = (
                full_text[:25000]
                + "\n\n# [... Notebook çok uzun olduğu için orta bölüm kısaltıldı ...]\n\n"
                + full_text[-18000:]
            )

        return full_text
    except Exception as e:
        return f"Notebook parse edilirken hata: {str(e)}"


def get_ml_file_from_student_folder(service, student_folder_id):
    """Öğrenci klasöründen en güncel .ipynb (yoksa .py) dosyasını çeker; kodu, adını ve Drive linkini döndürür."""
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

        ipynb_file = None
        py_file = None
        for f in files:
            name_lower = f["name"].lower()
            mime = f.get("mimeType", "")

            if mime.startswith("application/vnd.google-apps"):
                continue

            if name_lower.endswith(".ipynb") and ipynb_file is None:
                ipynb_file = f
            elif name_lower.endswith(".py") and py_file is None:
                py_file = f

        # Öncelik en güncel .ipynb dosyasında; yoksa en güncel .py alınır
        target_file = ipynb_file or py_file
        if not target_file:
            return (
                None,
                "Klasörde .ipynb veya .py uzantılı dosya bulunamadı.",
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
        if file_name.lower().endswith(".ipynb"):
            code_content = parse_jupyter_notebook(raw_bytes)
        else:
            decoded = raw_bytes.decode("utf-8", errors="ignore")
            code_content = f"# DOSYA TİPİ: Python Betiği ({file_name})\n\n{decoded}"
            if len(code_content) > 45000:
                code_content = (
                    code_content[:25000]
                    + "\n\n# [... Kod çok uzun olduğu için orta bölüm kısaltıldı ...]\n\n"
                    + code_content[-18000:]
                )

        return code_content, file_name, drive_link

    except Exception as e:
        return None, f"ML dosyası okuma hatası: {str(e)}", None