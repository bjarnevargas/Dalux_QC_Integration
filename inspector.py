"""
Inspector Dalux — abre el modal de un registro específico, extrae todos los campos
y descarga PDFs adjuntos.

Uso:
    python inspector.py QIC-128E05-242
    python inspector.py Q-WIR-7675
    python inspector.py Q-MIR-1159 --download-pdfs
    python inspector.py --list-attachments QIC-128E05-25
"""

import asyncio
import sys
import json
import re
import os
from pathlib import Path
from datetime import datetime
from playwright.async_api import async_playwright, Page

# Reutilizar la configuración del sync
from dalux_sync import (
    BASE_URL, CHROME_USER_DATA, CHROME_PROFILE, DB_PATH,
    URLS, SEL,
    init_db, create_browser,
    detect_record_type, wait_for_table,
    read_modal_content, close_modal, parse_modal_text,
)

DOWNLOADS_DIR = Path("downloads")


# ── Localizar un registro en la tabla ─────────────────────────────────────────

async def find_and_open_record(page: Page, number: str) -> bool:
    """
    Navega a la lista apropiada, busca el número y abre su modal de detalle.
    Retorna True si lo encontró y abrió.
    """
    record_type = detect_record_type(number)
    print(f"  Tipo detectado: {record_type}")

    # Determinar URL de lista
    if record_type in ("WIR", "Q-TA", "F-Issue", "CO-FCR"):
        dest_url = URLS["all_tasks"]
    elif record_type == "MIR":
        dest_url = URLS["mir_slcjv"]
    else:
        dest_url = URLS["all_checklists"]

    print(f"  Navegando a {dest_url}...")
    await page.goto(dest_url)
    await wait_for_table(page)

    # Intentar búsqueda con el número exacto en las filas visibles paginando
    page_num = 0
    while True:
        page_num += 1
        rows = await page.query_selector_all(SEL["row"])
        for row_el in rows:
            cells = await row_el.query_selector_all(SEL["cell"])
            for cell in cells:
                txt = (await cell.inner_text()).strip()
                if txt == number:
                    print(f"  Encontrado en página {page_num}")
                    await row_el.click()
                    await page.wait_for_timeout(400)

                    # Abrir el detalle
                    view_btn = page.locator(SEL["view_btn"])
                    if await view_btn.count() > 0:
                        await view_btn.first.click()
                    else:
                        await row_el.dblclick()

                    await page.wait_for_selector(SEL["dialog"], timeout=10000)
                    return True

        # Pasar a siguiente página
        next_btn = page.locator("button[aria-label='next']")
        if await next_btn.count() == 0 or not await next_btn.is_enabled():
            break
        await next_btn.click()
        await page.wait_for_timeout(1000)
        await wait_for_table(page)

    print(f"  [!] No se encontró {number} en la tabla.")
    return False


# ── Descargar PDFs ─────────────────────────────────────────────────────────────

async def download_pdf(page: Page, filename: str, dest_dir: Path) -> bool:
    """
    Hace click en el dlx-file-attachment-component cuyo texto coincide con el filename
    y espera la descarga automática del navegador.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / filename

    if dest_file.exists():
        print(f"    [skip] Ya existe: {filename}")
        return True

    # Buscar el componente con ese nombre
    comps = await page.query_selector_all(f"{SEL['dialog']} {SEL['file_attach']}")
    target = None
    for comp in comps:
        text = (await comp.inner_text()).strip()
        if text == filename:
            target = comp
            break

    if not target:
        print(f"    [!] No encontrado: {filename}")
        return False

    print(f"    Descargando {filename}...")
    try:
        async with page.expect_download(timeout=30000) as dl_info:
            await target.click()
        download = await dl_info.value
        await download.save_as(dest_file)
        print(f"    ✓ Guardado en {dest_file}")
        return True
    except Exception as e:
        print(f"    [ERROR] {e}")
        return False


# ── Función principal del inspector ───────────────────────────────────────────

async def inspect_record(
    number: str,
    download_pdfs: bool = False,
    save_to_db: bool = True,
) -> dict:
    """
    Abre el modal de un registro, extrae todos sus campos y (opcionalmente) descarga PDFs.
    Retorna el dict con todos los datos extraídos.
    """
    print(f"\n{'='*60}")
    print(f"  Inspector: {number}")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}\n")

    conn = init_db(DB_PATH)
    pw, ctx, page = await create_browser()

    result = {
        "number":      number,
        "type":        detect_record_type(number),
        "found":       False,
        "fields":      {},
        "attachments": [],
        "raw_text":    "",
    }

    try:
        found = await find_and_open_record(page, number)
        if not found:
            return result

        result["found"] = True
        raw_text, attachments = await read_modal_content(page)
        fields = parse_modal_text(raw_text, result["type"])

        result["raw_text"]    = raw_text
        result["fields"]      = fields
        result["attachments"] = attachments

        # Mostrar campos extraídos
        print(f"\n── Campos extraídos ({len(fields)}) ──")
        for k, v in fields.items():
            print(f"  {k:<35} {str(v)[:80]}")

        # Mostrar adjuntos
        print(f"\n── Adjuntos ({len(attachments)}) ──")
        for att in attachments:
            print(f"  📎 {att['filename']}")
            if att.get("context"):
                ctx_short = att["context"][:80].replace("\n", " ")
                print(f"     └─ {ctx_short}")

        # Descargar PDFs si se solicitó
        if download_pdfs and attachments:
            pdf_dir = DOWNLOADS_DIR / number.replace("/", "_")
            print(f"\n── Descargando PDFs → {pdf_dir} ──")
            pdf_files = [a for a in attachments if a["filename"].lower().endswith(".pdf")]
            for att in pdf_files:
                await download_pdf(page, att["filename"], pdf_dir)

        # Guardar en DB
        if save_to_db:
            from dalux_sync import save_detail
            save_detail(conn, number, raw_text, fields, attachments)
            print(f"\n✓ Guardado en {DB_PATH}")

        await close_modal(page)

    except Exception as e:
        print(f"\n[ERROR] {e}")
        import traceback
        traceback.print_exc()
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()

    return result


async def list_all_attachments(number: str):
    """Lista todos los adjuntos de un registro desde la DB o abriéndolo."""
    conn = init_db(DB_PATH)

    # Primero intentar desde DB
    row = conn.execute(
        "SELECT attachments, raw_text FROM checklists WHERE number=? "
        "UNION SELECT attachments, raw_text FROM tasks WHERE number=?",
        (number, number)
    ).fetchone()

    if row and row["attachments"]:
        try:
            atts = json.loads(row["attachments"])
            print(f"\n── Adjuntos de {number} (desde DB) ──")
            for a in atts:
                print(f"  📎 {a}")
            conn.close()
            return
        except Exception:
            pass

    # Si no está en DB, abrir el modal
    conn.close()
    result = await inspect_record(number, download_pdfs=False, save_to_db=True)
    if result["found"]:
        print(f"\n── Adjuntos encontrados: {len(result['attachments'])} ──")


# ── Entrypoint CLI ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    args = sys.argv[1:]

    if not args:
        print("Uso: python inspector.py <número> [--download-pdfs]")
        print("     python inspector.py --list-attachments <número>")
        print("\nEjemplos:")
        print("  python inspector.py QIC-128E05-242")
        print("  python inspector.py Q-WIR-7675 --download-pdfs")
        print("  python inspector.py Q-MIR-1159")
        print("  python inspector.py --list-attachments QIC-128E05-25")
        sys.exit(1)

    if args[0] == "--list-attachments":
        if len(args) < 2:
            print("Falta el número de registro")
            sys.exit(1)
        asyncio.run(list_all_attachments(args[1]))
    else:
        number       = args[0]
        download_pdfs = "--download-pdfs" in args
        asyncio.run(inspect_record(number, download_pdfs=download_pdfs))
