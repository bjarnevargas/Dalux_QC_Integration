"""
Dalux Build sync
Usa Chrome real con perfil persistente para mantener la sesión activa.
Estrategia de 2 capas: primero listas rápidas, luego detalle bajo demanda.
"""

import asyncio
import sqlite3
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from playwright.async_api import async_playwright, Page, BrowserContext

# ── Configuración ──────────────────────────────────────────────────────────────
BASE_URL   = "https://node1.build.dalux.com/client/YOUR_CLIENT_ID/quality-control"
CLIENT_ID  = "YOUR_CLIENT_ID"

# Ajusta esta ruta a tu usuario de Windows
CHROME_USER_DATA = r"C:\Users\YOUR_USERNAME\AppData\Local\DaluxScraper"
CHROME_PROFILE   = "Default"

DB_PATH = Path("dalux.db")

# URLs principales conocidas
URLS = {
    "all_tasks":      f"{BASE_URL}/tasks/YOUR_TASK_VIEW_ID",
    "all_checklists": f"{BASE_URL}/forms/all",
    "qc_structures":  f"{BASE_URL}/forms/work-package/YOUR_WORKPACKAGE_ID",
    "mir_slcjv":      f"{BASE_URL}/forms/workflow/YOUR_WORKFLOW_ID",
}

# Carpetas QC conocidas (IDs se descubren en discover_folder_ids)
QC_FOLDERS_KNOWN = {
    "QC-Structures":                None,   # populate via discover_folder_ids
    "MIR - SLCJV":                  None,
    "QC-Blasting & Earthworks - ROA": None,
    "QC-Blasting & Earthworks - STR": None,
    "QC-Dry Stone Wall":            None,
    "QC-MEP":                       None,
    "QC-NSB-New Sotra Bridge":      None,
    "QC-QHSE, Sotra Link CJV":      None,
    "QC-Roads":                     None,
    "QC-Rock Support":              None,
    "QC-Tunnel works":              None,
    "QC-Utilities":                 None,
}

# Selectores DOM confirmados
SEL = {
    "table":         "table.virtual-table",
    "row":           "table.virtual-table tbody tr.virtual-table-row",
    "cell":          "td.virtual-data-grid-cell",
    "header":        "th.data-grid-cell",
    "dialog":        "#dlx-dialog-window",
    "dialog_scroll": "#dlx-dialog-window .fill.p-3.overflow-y-auto",
    "file_attach":   "dlx-file-attachment-component",
    "view_btn":      "button:has-text('View')",
}


# ── Base de datos ──────────────────────────────────────────────────────────────

def init_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS checklists (
            id            INTEGER PRIMARY KEY,
            number        TEXT UNIQUE,
            type          TEXT,
            workflow      TEXT,
            folder        TEXT,
            status        TEXT,
            sotralink_area TEXT,
            area_usuario  TEXT,
            area2         TEXT,
            reference     TEXT,
            chainage      TEXT,
            obs           TEXT,
            obs_metadata  TEXT,
            works_performed_by TEXT,
            d1_status     TEXT,
            d1_comment    TEXT,
            values_json   TEXT,
            itp_code      TEXT,
            work_package  TEXT,
            created_by    TEXT,
            created_date  TEXT,
            modified_by   TEXT,
            modified_date TEXT,
            gps           TEXT,
            coordinates   TEXT,
            linked_tasks_count INTEGER,
            detail_url    TEXT,
            edited_locally INTEGER DEFAULT 0,
            raw_text      TEXT,
            attachments   TEXT,
            scraped_at    TEXT
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id            INTEGER PRIMARY KEY,
            number        TEXT UNIQUE,
            type          TEXT,
            title         TEXT,
            status        TEXT,
            sotralink_area TEXT,
            workflow      TEXT,
            work_package  TEXT,
            created_by    TEXT,
            created_date  TEXT,
            inspection_datetime TEXT,
            responsible   TEXT,
            responsible_company TEXT,
            deadline      TEXT,
            linked_checklist TEXT,
            reference     TEXT,
            area_project  TEXT,
            discipline    TEXT,
            severity      TEXT,
            last_action   TEXT,
            last_actor    TEXT,
            current_holder TEXT,
            description   TEXT,
            raw_text      TEXT,
            attachments   TEXT,
            scraped_at    TEXT
        );

        CREATE TABLE IF NOT EXISTS attachments (
            id            INTEGER PRIMARY KEY,
            parent_number TEXT,
            parent_type   TEXT,
            filename      TEXT,
            field_context TEXT,
            scraped_at    TEXT
        );

        CREATE TABLE IF NOT EXISTS folder_ids (
            id          INTEGER PRIMARY KEY,
            name        TEXT UNIQUE,
            folder_type TEXT,
            dalux_id    TEXT,
            url         TEXT,
            discovered_at TEXT
        );

        CREATE TABLE IF NOT EXISTS scrape_log (
            id         INTEGER PRIMARY KEY,
            run_type   TEXT,
            url        TEXT,
            records    INTEGER,
            started_at TEXT,
            finished_at TEXT,
            error      TEXT
        );
    """)
    conn.commit()

    # Migraciones para columnas añadidas después de la versión inicial
    for col, typedef in [
        ("detail_url",    "TEXT"),
        ("edited_locally","INTEGER DEFAULT 0"),
        ("area2",         "TEXT"),
    ]:
        try:
            conn.execute(f"ALTER TABLE checklists ADD COLUMN {col} {typedef}")
            conn.commit()
        except sqlite3.OperationalError:
            pass  # columna ya existe

    return conn


# ── Browser ────────────────────────────────────────────────────────────────────

async def create_browser() -> tuple:
    """Abre Chrome real con perfil dedicado para Dalux (no el perfil Default del sistema)."""
    playwright = await async_playwright().start()
    context = await playwright.chromium.launch_persistent_context(
        user_data_dir=CHROME_USER_DATA,
        channel="chrome",
        headless=False,
        slow_mo=150,
        viewport={"width": 1400, "height": 900},
        # Quitar flags de Playwright que rompen las cookies de sesión en Dalux
        ignore_default_args=[
            "--disable-sync",
            "--disable-background-networking",
            "--disable-extensions",
            "--disable-component-update",
            "--metrics-recording-only",
            "--no-first-run",
            "--disable-default-apps",
            "--disable-component-extensions-with-background-pages",
            "--disable-background-timer-throttling",
        ],
    )
    page = context.pages[0] if context.pages else await context.new_page()

    # No navegar programáticamente — dejar que el usuario inicie sesión
    # y llegue al módulo de calidad por su cuenta
    print("\n" + "="*60)
    print("  Inicia sesión en Dalux en la ventana de Chrome.")
    print("  Navega a: Quality Control → All Checklists")
    print(f"  URL objetivo: {BASE_URL}/forms/all")
    print("  Cuando estés en esa página, vuelve aquí y presiona ENTER.")
    print("="*60)
    input("\n  > Presiona ENTER cuando estés en Dalux Quality Control: ")
    await page.wait_for_timeout(1000)

    current = page.url
    print(f"  URL actual: {current}")
    if "login" in current.lower():
        print("  [!] Aún en login — el sync intentará continuar de todos modos.")

    return playwright, context, page


async def wait_for_table(page: Page, timeout: int = 30000) -> bool:
    """
    Espera a que la tabla de Dalux termine de cargar.
    Retorna False si está vacía, True si tiene datos.

    Señales confirmadas por inspección DOM:
      - [data-cy="data-grid-no-data"]      → vacío (aparece solo cuando carga terminó y no hay datos)
      - [data-cy="data-grid-virtualization"] → tiene datos
      - dlx-view-paging                     → tiene datos (ausente cuando vacío)
    Estrategia: esperar primero que el grid esté en DOM, luego resolver vacío vs datos.
    """
    # 1. Esperar a que el contenedor del grid aparezca
    try:
        await page.wait_for_selector('[data-cy="data-grid-content"]', timeout=timeout)
    except Exception:
        # Fallback por si el selector cambia
        try:
            await page.wait_for_selector(
                '[data-cy="data-grid-virtualization"], table.virtual-table',
                timeout=timeout
            )
        except Exception:
            return False

    # 2. Esperar a que el timestamp se estabilice (señal de carga completada)
    try:
        await page.wait_for_function("""() => {
            const ts = document.querySelector('[data-cy="data-grid-timestamp"]');
            return ts && ts.getAttribute('data-cy-timestamp') !== null;
        }""", timeout=timeout)
    except Exception:
        pass  # Continuar aunque no haya timestamp

    # 3. Resolver: ¿vacío o con datos?
    try:
        if await page.locator('[data-cy="data-grid-no-data"]').is_visible(timeout=500):
            return False
    except Exception:
        pass

    try:
        if await page.locator('[data-cy="data-grid-virtualization"]').is_visible(timeout=500):
            return True
        if await page.locator('dlx-view-paging').count() > 0:
            return True
    except Exception:
        pass

    # 4. Último recurso: buscar filas directamente
    try:
        rows = await page.query_selector_all('[data-cy^="data-grid-row-"]')
        if rows:
            return True
    except Exception:
        pass

    return False


async def ensure_column_groups(page: Page, groups: list[str] = ("Values", "Status")):
    """
    Activa columnas en el column picker de Dalux.
    - "Values" es un GRUPO (data-cy="tree-view-node-Values") con checkbox indeterminate/checked
    - "Status" es una COLUMNA INDIVIDUAL (data-cy="tree-view-node-Status") con checkbox simple
    Estructura confirmada por inspección DOM.
    """
    try:
        add_btn = page.locator('[data-cy="add-column-button"]')
        if await add_btn.count() == 0:
            return
        await add_btn.click()
        try:
            await page.wait_for_selector("dlx-view-column-selection-popover", timeout=3000)
        except Exception:
            await page.keyboard.press("Escape")
            return
        await page.wait_for_timeout(600)

        groups_js = list(groups)
        result = await page.evaluate("""(groups) => {
            const popover = document.querySelector('dlx-view-column-selection-popover');
            if (!popover) return 'no-popover';

            const results = {};
            for (const groupName of groups) {
                // Buscar por data-cy primero (más fiable)
                const cyNode = popover.querySelector(`[data-cy="tree-view-node-${groupName}"]`);
                let cb = null;

                if (cyNode) {
                    // El checkbox está dentro del nodo o en su contenedor inmediato
                    cb = cyNode.querySelector('input[type="checkbox"]');
                    if (!cb) {
                        // Subir hasta encontrarlo
                        let p = cyNode;
                        for (let i = 0; i < 4; i++) {
                            p = p.parentElement;
                            if (!p) break;
                            cb = p.querySelector('input[type="checkbox"]');
                            if (cb) break;
                        }
                    }
                }

                // Fallback: buscar por texto exacto
                if (!cb) {
                    const allTexts = popover.querySelectorAll('dlx-text, span, label');
                    for (const el of allTexts) {
                        if (el.textContent.trim() === groupName) {
                            let p = el;
                            for (let i = 0; i < 6; i++) {
                                p = p.parentElement;
                                if (!p) break;
                                cb = p.querySelector('input[type="checkbox"]');
                                if (cb) break;
                            }
                            if (cb) break;
                        }
                    }
                }

                if (!cb) { results[groupName] = 'no-checkbox'; continue; }

                // Grupos (Values): pueden estar en indeterminate → necesitan 2 clicks
                // Columnas individuales (Status): solo checked/unchecked
                let clicks = 0;
                if (cb.indeterminate) { cb.click(); clicks++; }
                if (!cb.checked)      { cb.click(); clicks++; }
                results[groupName] = cb.checked ? `ok-${clicks}clicks` : `failed-${clicks}clicks`;
            }
            return results;
        }""", groups_js)

        await page.wait_for_timeout(500)

        if result == 'no-popover':
            print(f"  [warn] ensure_column_groups: no-popover")
            await page.keyboard.press("Escape")
            return

        ok_btn = page.locator("dlx-view-column-selection-popover button.btn-primary")
        if await ok_btn.count() > 0:
            await ok_btn.click()
        else:
            await page.keyboard.press("Escape")

        # Esperar a que la tabla se refresque con las nuevas columnas
        prev_ts = await page.locator('[data-cy="data-grid-timestamp"]').get_attribute("data-cy-timestamp")
        try:
            await page.wait_for_function(
                f"""() => {{
                    const ts = document.querySelector('[data-cy="data-grid-timestamp"]');
                    return ts && ts.getAttribute('data-cy-timestamp') !== {json.dumps(prev_ts)};
                }}""",
                timeout=5000
            )
        except Exception:
            await page.wait_for_timeout(800)  # fallback si no hay timestamp
        print(f"  ✓ Grupos de columnas activados: {result}")

    except Exception as e:
        print(f"  [warn] ensure_column_groups: {e}")
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass


# Alias para compatibilidad con llamadas existentes
async def ensure_values_columns(page: Page):
    await ensure_column_groups(page, ["Values", "Status"])


async def ensure_all_columns(page: Page):
    """
    Activa TODAS las columnas usando el checkbox raíz 'Columns' del picker.
    Úsalo antes de exportar Excel para tener todos los campos disponibles.
    """
    try:
        ts_before = await page.locator('[data-cy="data-grid-timestamp"]').get_attribute("data-timestamp") \
            if await page.locator('[data-cy="data-grid-timestamp"]').count() > 0 else None

        # Abrir picker
        await page.locator('[data-cy="add-column-button"]').click()
        await page.wait_for_timeout(600)

        # Click en checkbox raíz "Columns" para seleccionar todo
        root_cb = page.locator('[data-cy="checkbox-component-Columns"]')
        if await root_cb.count() > 0:
            # Si ya está marcado (indeterminate o checked), desmarcamos y volvemos a marcar
            state = await root_cb.evaluate("el => el.querySelector('input')?.checked")
            if state:
                await root_cb.click()
                await page.wait_for_timeout(200)
            await root_cb.click()
            await page.wait_for_timeout(200)

        # OK
        await page.locator('[data-cy="column-selector-ok-button"]').click()

        # Esperar que la tabla se actualice
        if ts_before:
            try:
                await page.wait_for_function(
                    f"() => document.querySelector('[data-cy=\"data-grid-timestamp\"]')?.getAttribute('data-timestamp') !== '{ts_before}'",
                    timeout=15000
                )
            except Exception:
                await page.wait_for_timeout(1500)
        else:
            await page.wait_for_timeout(1500)

        print("  ✓ Todas las columnas activadas")
    except Exception as e:
        print(f"  [warn] ensure_all_columns: {e}")
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass


# ── Paginación ─────────────────────────────────────────────────────────────────

async def get_pagination_info(page: Page) -> tuple[int, int]:
    """Devuelve (total_records, records_per_page) desde el texto 'Showing X-Y of Z'."""
    try:
        body = await page.inner_text("body")
        m = re.search(r"Showing\s+(\d+)-(\d+)\s+of\s+([\d,]+)", body)
        if m:
            per_page = int(m.group(2)) - int(m.group(1)) + 1
            total    = int(m.group(3).replace(",", ""))
            return total, per_page
    except Exception:
        pass
    return 0, 100


async def debug_pagination(page: Page):
    """Imprime todos los botones de la página para diagnóstico."""
    buttons = await page.query_selector_all("button")
    print(f"  [debug-pag] {len(buttons)} botones totales:")
    for b in buttons:
        aria = (await b.get_attribute("aria-label") or "").strip()
        txt  = (await b.inner_text()).strip()[:30]
        dis  = await b.get_attribute("disabled")
        if aria or txt:
            print(f"    aria='{aria}'  txt='{txt}'  disabled={dis is not None}")


async def go_next_page(page: Page, debug: bool = False) -> bool:
    """
    Click en el botón siguiente (›) del paginador dlx-view-paging.
    Estructura confirmada: dlx-view-paging > dlx-floating-toolbar > div > button[chevron_right]
    No tiene data-cy — se localiza por el ícono .dlx-ii-chevron_right-24.
    """
    try:
        pager = page.locator("dlx-view-paging")
        if await pager.count() == 0:
            if debug:
                print("  [debug] no se encontró dlx-view-paging")
            return False

        next_btn = pager.locator("button").filter(
            has=page.locator(".dlx-ii-chevron_right-24")
        )
        if await next_btn.count() == 0:
            if debug:
                print("  [debug] no se encontró botón chevron_right en paginador")
            return False

        if await next_btn.is_disabled():
            return False  # Última página

        await next_btn.click()
        await page.wait_for_timeout(1200)
        return True

    except Exception as e:
        print(f"  [warn] go_next_page: {e}")
    return False


# ── Leer tabla ─────────────────────────────────────────────────────────────────

async def read_table_headers(page: Page) -> dict[int, str]:
    """
    Retorna {col_number: nombre} donde col_number es el índice absoluto
    del data-cy de las celdas (data-grid-cell-{col}-{row}).

    Estrategia: en cada posición de scroll, ordena los headers visibles por X
    y las celdas de la fila 0 por X, y los empareja en orden. Más robusto que
    comparar centros con tolerancia fija.
    """
    header_map: dict[int, str] = {}
    scroll_container = page.locator('[data-cy="data-grid-virtualization"]').first
    has_scroll = await scroll_container.count() > 0

    try:
        scroll_width = await scroll_container.evaluate("el => el.scrollWidth") if has_scroll else 5000
    except Exception:
        scroll_width = 15000

    step = 800
    positions = list(range(0, scroll_width + step, step)) + [scroll_width]

    for sx in positions:
        if has_scroll:
            await scroll_container.evaluate(f"""el => {{
                el.scrollLeft = {sx};
                el.dispatchEvent(new Event('scroll', {{ bubbles: false }}));
            }}""")
            await page.wait_for_timeout(200)

        try:
            result = await page.evaluate("""() => {
                const map = {};

                // Headers visibles, ordenados por posición X
                const headers = Array.from(
                    document.querySelectorAll('[data-cy^="data-grid-header-"]')
                ).filter(th => th.getBoundingClientRect().width > 5)
                 .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);

                // Intentar con filas 0, 1, 2 hasta encontrar celdas suficientes
                let bestCells = [];
                for (let row = 0; row <= 4; row++) {
                    const cells = Array.from(
                        document.querySelectorAll(`[data-cy^="data-grid-cell-"][data-cy$="-${row}"]`)
                    ).filter(td => td.getBoundingClientRect().width > 0)
                     .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
                    if (cells.length > bestCells.length) bestCells = cells;
                    if (bestCells.length >= headers.length) break;
                }

                // Emparejar por orden: nth header → nth cell (mismo scroll, misma posición)
                // Solo emparejar si los centros X están razonablemente cerca (< 60% del ancho)
                for (let i = 0; i < headers.length; i++) {
                    const th = headers[i];
                    const text = th.textContent.trim();
                    if (!text) continue;

                    const thRect = th.getBoundingClientRect();
                    const thCX = thRect.left + thRect.width / 2;

                    // Buscar la celda cuyo centro X está más cerca del header
                    let bestCell = null, bestDist = Infinity;
                    for (const td of bestCells) {
                        const tdRect = td.getBoundingClientRect();
                        const tdCX = tdRect.left + tdRect.width / 2;
                        const dist = Math.abs(thCX - tdCX);
                        // Tolerancia: mitad del ancho del header o 80px, el mayor
                        const tol = Math.max(thRect.width / 2, 80);
                        if (dist < tol && dist < bestDist) {
                            bestDist = dist;
                            bestCell = td;
                        }
                    }

                    if (bestCell) {
                        const m = bestCell.getAttribute('data-cy').match(/data-grid-cell-(\\d+)-/);
                        if (m) {
                            const col = parseInt(m[1]);
                            if (!(col in map)) map[col] = text;
                        }
                    }
                }
                return map;
            }""")
            if result:
                for k, v in result.items():
                    if int(k) not in header_map:
                        header_map[int(k)] = v
        except Exception:
            pass

    if has_scroll:
        await scroll_container.evaluate("el => el.scrollLeft = 0")

    return header_map


async def read_table_rows(page: Page, headers: dict[int, str]) -> list[dict]:
    """
    Lee todas las filas de la tabla virtual.

    Estrategia: medir el viewport del contenedor y el área total scrolleable,
    luego recorrer todas las secciones (viewport_w × viewport_h) de forma
    sistemática — como una cuadrícula — garantizando cobertura completa.
    Cada celda se lee cuando está visible, con tiempo de espera para Angular.
    """
    collected: dict[str, dict] = {}

    scroll_container = page.locator('[data-cy="data-grid-virtualization"]').first
    has_scroll = await scroll_container.count() > 0

    # Medir dimensiones reales del contenedor virtual
    dims = {"sw": 5000, "sh": 3000, "vw": 1200, "vh": 600}
    if has_scroll:
        try:
            dims = await scroll_container.evaluate("""el => ({
                sw: el.scrollWidth,
                sh: el.scrollHeight,
                vw: el.clientWidth,
                vh: el.clientHeight
            })""")
        except Exception:
            pass

    scroll_width  = dims["sw"]
    scroll_height = dims["sh"]
    view_w        = max(dims["vw"], 400)
    view_h        = max(dims["vh"], 300)

    # Secciones horizontales y verticales con 20% de overlap para no perder bordes
    step_x = max(int(view_w * 0.85), 400)
    step_y = max(int(view_h * 0.85), 250)
    xs = list(range(0, scroll_width,  step_x)) + [scroll_width]
    ys = list(range(0, scroll_height, step_y)) + [scroll_height]

    print(f"  [scan] área total {scroll_width}×{scroll_height}px  "
          f"viewport {view_w}×{view_h}px  "
          f"→ {len(xs)} col-secciones × {len(ys)} fil-secciones")

    # Buffer que acumula celdas de todos los scrolls horizontales de una misma
    # posición vertical. Se vacía al cambiar sy. Clave: row_i del DOM.
    row_buffer: dict[str, dict[int, str]] = {}

    async def collect_into_buffer():
        """Agrega celdas visibles al buffer del sy actual."""
        cells_data = await page.evaluate("""() => {
            const cells = document.querySelectorAll('td[data-cy^="data-grid-cell-"]');
            return Array.from(cells).map(td => ({
                cy: td.getAttribute('data-cy'),
                text: td.textContent.trim()
            }));
        }""")
        for item in cells_data:
            m = re.match(r"data-grid-cell-(\d+)-(\d+)", item["cy"] or "")
            if not m:
                continue
            col_i, row_i = int(m.group(1)), m.group(2)
            if row_i not in row_buffer:
                row_buffer[row_i] = {}
            if item["text"]:
                row_buffer[row_i][col_i] = item["text"]

    def flush_buffer():
        """Vuelca el buffer a collected usando col 0 (No.) como clave única."""
        for row_i, cols in row_buffer.items():
            no_val = cols.get(0, "")
            key = no_val if no_val else f"_row_{row_i}"
            if key not in collected:
                collected[key] = {}
            for col_i, text in cols.items():
                col_name = headers.get(col_i, f"col_{col_i}")
                if col_name not in collected[key] or not collected[key][col_name]:
                    collected[key][col_name] = text
        row_buffer.clear()

    if not has_scroll:
        await collect_visible_rows()
        return list(collected.values())

    # Obtener posición del contenedor para mouse.wheel (scroll vertical nativo)
    box = await scroll_container.bounding_box() or {"x": 400, "y": 300, "width": view_w, "height": view_h}
    center_x = box["x"] + box["width"]  / 2
    center_y = box["y"] + box["height"] / 2

    async def scroll_x_to(sx: int):
        """Scroll horizontal via evaluate + dispatch (no afecta Angular vertical CDK)."""
        await scroll_container.evaluate(f"""el => {{
            el.scrollLeft = {sx};
            el.dispatchEvent(new Event('scroll', {{ bubbles: false }}));
        }}""")
        await page.wait_for_timeout(250)

    async def scroll_y_to(sy: int):
        """Scroll vertical nativo via mouse.wheel para que Angular CDK re-renderice."""
        # Calcular el scrollTop actual y la delta necesaria
        current = await scroll_container.evaluate("el => el.scrollTop")
        delta = sy - current
        if abs(delta) < 5:
            return
        # Enviar wheel en pasos de 300px para que Angular procese cada evento
        step = 300 if delta > 0 else -300
        sent = 0
        while abs(sent) < abs(delta):
            d = step if abs(delta - sent) > abs(step) else (delta - sent)
            await page.mouse.move(center_x, center_y)
            await page.mouse.wheel(0, d)
            sent += d
            await page.wait_for_timeout(150)
        await page.wait_for_timeout(200)

    # Volver al inicio vertical (nativo)
    await page.mouse.move(center_x, center_y)
    await page.mouse.wheel(0, -scroll_height)  # scroll máximo hacia arriba
    await page.wait_for_timeout(400)

    # Recorrer cuadrícula: filas externas (vertical nativo), columnas internas (horizontal evaluate)
    for sy in ys:
        await scroll_y_to(sy)
        row_buffer.clear()
        for sx in xs:
            await scroll_x_to(sx)
            await collect_into_buffer()
        flush_buffer()
        await scroll_x_to(0)

    # Volver al inicio
    await page.mouse.move(center_x, center_y)
    await page.mouse.wheel(0, -scroll_height)
    await scroll_x_to(0)
    # Limpiar entradas sin No. si hay versión con No. del mismo registro
    nos = {v.get("No.", "") for v in collected.values() if v.get("No.")}
    return [v for k, v in collected.items() if not k.startswith("_row_") or v.get("No.", "") not in nos]


async def close_side_panel(page: Page):
    """Cierra el panel lateral dlx-field-checklist-report-field-dialog si está abierto."""
    try:
        panel = page.locator("dlx-field-checklist-report-field-dialog")
        if await panel.count() > 0:
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(300)
    except Exception:
        pass


async def click_by_cy(page: Page, data_cy: str) -> bool:
    """
    Clickea un nodo del sidebar usando su data-cy exacto.
    Más confiable que click_sidebar_item cuando hay nodos con el mismo nombre.
    Hace scroll al elemento si está fuera de la vista (virtual scroll del sidebar).
    """
    try:
        el = page.locator(f'[data-cy="{data_cy}"]').first
        if await el.count() > 0:
            await el.scroll_into_view_if_needed()
            await el.click()
            await page.wait_for_timeout(1500)
            return True
    except Exception:
        pass
    return False


async def click_sidebar_item(page: Page, text: str, folder_id: str = "",
                             parent_text: str = "") -> bool:
    """
    Hace click en el item del sidebar.
    Estrategia (en orden):
    1. data-cy="tree-view-node-{text}" — Dalux usa este patrón en todos los nodos del treeview
    2. folder_id en href/routerLink
    3. Texto exacto en dlx-treeview-node
    4. Fallback genérico por texto
    """
    # 1. data-cy — patrón confirmado por inspección DOM en Dalux
    cy_sel = f'[data-cy="tree-view-node-{text}"]'
    try:
        el = page.locator(cy_sel).first
        if await el.count() > 0:
            await el.click()
            await page.wait_for_timeout(1500)
            return True
    except Exception:
        pass

    # 2. Si hay padre, expandirlo primero
    if parent_text:
        parent_cy = f'[data-cy="tree-view-node-{parent_text}"]'
        try:
            p = page.locator(parent_cy).first
            if await p.count() > 0:
                await p.click()
                await page.wait_for_timeout(1000)
        except Exception:
            pass
        # Reintentar data-cy tras expandir padre
        try:
            el = page.locator(cy_sel).first
            if await el.count() > 0:
                await el.click()
                await page.wait_for_timeout(1500)
                return True
        except Exception:
            pass

    # 3. Buscar por folder_id en href/routerLink
    if folder_id:
        candidates = await page.query_selector_all(
            f"a[href*='{folder_id}'], [routerlink*='{folder_id}'], "
            f"[ng-reflect-router-link*='{folder_id}'], [href*='{folder_id}']"
        )
        if candidates:
            await candidates[0].click()
            await page.wait_for_timeout(1500)
            return True

    # 4. Texto en dlx-treeview-node (Angular component)
    treeview_nodes = await page.query_selector_all("dlx-treeview-node")
    for el in treeview_nodes:
        try:
            el_text = (await el.inner_text()).strip()
        except Exception:
            continue
        if text.lower() in el_text.lower() and len(el_text) < 300:
            await el.click()
            await page.wait_for_timeout(1500)
            return True

    # 5. Fallback genérico por texto
    candidates = await page.query_selector_all(
        "a, button, [role='treeitem'], [role='menuitem'], "
        "[class*='item'], [class*='node'], [class*='folder'], li, span"
    )
    for el in candidates:
        try:
            el_text = (await el.inner_text()).strip()
        except Exception:
            continue
        if text.lower() in el_text.lower() and len(el_text) < 300:
            await el.click()
            await page.wait_for_timeout(1500)
            return True
    return False


async def scrape_full_list(page: Page, section_name: str,
                           sidebar_text: str = "", folder_id: str = "",
                           total_override: int = 0) -> list[dict]:
    """
    Extrae todos los registros de la tabla actual usando paginación por clicks.
    Navega via click en sidebar (por ID si está disponible, por texto como fallback).
    Si sidebar_text está vacío, asume que la página ya está en la sección correcta.
    total_override: si > 0, para después de este número de registros (modo prueba).
    """
    if sidebar_text:
        found = await click_sidebar_item(page, sidebar_text, folder_id=folder_id)
        if not found:
            print(f"  [!] No encontré '{sidebar_text}' en el sidebar.")
            print(f"      Navega manualmente a {section_name} en Chrome y presiona ENTER.")
            input("  > ENTER: ")
        await page.wait_for_timeout(1000)

    has_table = await wait_for_table(page)
    if not has_table:
        return []

    total, per_page = await get_pagination_info(page)
    print(f"  Total registros: {total}, por página: {per_page}")

    if total == 0:
        print(f"  [skip] 0 registros — carpeta vacía.")
        return []

    # Activar columnas Values solo si hay registros
    await ensure_values_columns(page)

    headers   = await read_table_headers(page)
    hvals     = list(headers.values())
    d1_cols   = [h for h in hvals if "D1" in h]
    area_cols = [h for h in hvals if h.lower() in ("area", "sotralink area (1-11)")]
    status_col = "Status" in hvals
    print(f"  Columnas ({len(headers)}): {hvals[:6]}...")
    print(f"  [check] Status={'✓' if status_col else '✗'}  Area={area_cols or '✗'}  D1={d1_cols or '✗'}")

    all_rows   = []
    page_num   = 1
    seen_numbers = set()

    while True:
        rows = await read_table_rows(page, headers)
        new = 0
        for row in rows:
            # Detectar número de registro para evitar duplicados
            num = row.get("No.", row.get("_row_index", ""))
            if num not in seen_numbers:
                seen_numbers.add(num)
                all_rows.append(row)
                new += 1

        print(f"  Página {page_num}: {len(rows)} filas, {new} nuevas (total acumulado: {len(all_rows)})")

        if total and len(all_rows) >= total:
            break
        if total_override and len(all_rows) >= total_override:
            print(f"  [test] Límite de prueba alcanzado ({total_override})")
            break

        await close_side_panel(page)
        # debug=True en primera página para ver qué botones hay
        has_next = await go_next_page(page, debug=(page_num == 1))
        if not has_next:
            print(f"  [info] Sin botón siguiente en página {page_num} — fin de paginación")
            break
        page_num += 1
        await wait_for_table(page)

    return all_rows


# ── Parsear campos del modal ───────────────────────────────────────────────────

def parse_modal_text(raw_text: str, record_type: str = "") -> dict:
    """
    Extrae campos estructurados del innerText del modal de detalle.
    El header usa tabs (key\\tvalue); el body usa líneas "Campo\\nValor".
    """
    fields: dict = {}
    lines = [l.strip() for l in raw_text.split("\n") if l.strip()]

    # Parsear líneas con tabs (tabla de dos columnas del header)
    for line in lines:
        if "\t" in line:
            parts = [p.strip() for p in line.split("\t") if p.strip()]
            for i in range(0, len(parts) - 1, 2):
                if i + 1 < len(parts):
                    fields[parts[i]] = parts[i + 1]

    # Extraer campos del body con regex
    patterns = {
        "area_usuario":        r"(?:^|\n)Area\n(?:Changed by[^\n]*\n)?([^\n]+)",
        # Referencia: múltiples variantes del campo
        "reference":           r"(?:Road number/Structure number|Road number|Structure number|Structure no\./Road number/Chainage|Structure|Road)\n(?:Changed by[^\n]*\n)?([^\n]+)",
        # Works performed by: varía según tipo de QIC
        "works_performed_by":  r"Works performed by[^\n]*\n(?:Changed by[^\n]*\n)?([^\n]+)",
        # D1: el label puede terminar en "- Resp QCE" u otras variantes
        "d1_status":           r"D1 - Completed records received[^\n]*\n(?:Changed by[^\n]*\n)?([^\n]+)",
        # ITP code: puede estar en la misma línea "ITP code number: XXXX" o en la siguiente
        "itp_code":            r"ITP code number[:\s]+([^\n]+)",
        "obs":                 r"\bOBS\b\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "chainage":            r"Chainage\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "purpose":             r"Purpose\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "supplier_name":       r"Name of supplier\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "mar_linked":          r"MAR linked to MIR\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "delivery_date":       r"Date of delivery\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "category":            r"Categ(?:ory|oría)\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "description":         r"(?:Please describe the type of inspection|Description)\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "inspection_type":     r"Please choose the type of inspection\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "severity":            r"Severity level\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "discipline":          r"Discipline\n(?:Changed by[^\n]*\n)?([^\n]+)",
        "subcontractor":       r"Subcontractor\n(?:Changed by[^\n]*\n)?([^\n]+)",
    }

    for field, pattern in patterns.items():
        m = re.search(pattern, raw_text, re.MULTILINE | re.IGNORECASE)
        if m and field not in fields:
            val = m.group(1).strip()
            if val and not val.startswith("Changed by"):
                fields[field] = val

    # Normalizar SotraLink Area
    for key in ("SotraLink Area (1-11)", "sotralink_area"):
        if key in fields:
            fields["sotralink_area"] = fields.pop(key, fields.get("sotralink_area"))

    return fields


async def extract_modal_attachments(page: Page) -> list[dict]:
    """Extrae todos los dlx-file-attachment-component con su contexto."""
    attachments = []
    try:
        comps = await page.query_selector_all(f"{SEL['dialog']} {SEL['file_attach']}")
        for comp in comps:
            filename = (await comp.inner_text()).strip()
            if not filename:
                continue
            # Subir niveles para obtener contexto del campo
            try:
                ctx_el  = await comp.evaluate_handle(
                    "el => el.parentElement?.parentElement?.parentElement"
                )
                context = (await ctx_el.inner_text()).strip()[:200]
            except Exception:
                context = ""
            attachments.append({"filename": filename, "context": context})
    except Exception as e:
        print(f"    [warn] extract_attachments: {e}")
    return attachments


async def read_modal_content(page: Page) -> tuple[str, list[dict]]:
    """
    Asume que el modal #dlx-dialog-window ya está abierto.
    Extrae texto estructurado e adjuntos.

    Estrategia principal: dlx-checklist-report-items (confirmado por inspección DOM).
    Cada ítem del formulario tiene:
      - div.keyColumn  → nombre del campo
      - columna 2      → valor (YES/NO/On-going/etc.)
      - dlx-file-attachment-component → adjuntos
    El header usa dlx-field-report-two-columns con pares span key/value.
    """
    dialog = page.locator(SEL["dialog"])
    await dialog.wait_for(timeout=10000)

    # Esperar contenido Angular (en orden de preferencia)
    for wait_sel in [
        "dlx-checklist-report-items",
        f"{SEL['dialog']} dlx-field-overview",
        f"{SEL['dialog']} dlx-field-report-two-columns",
        f"{SEL['dialog']} table",
        f"{SEL['dialog']} .field-label",
    ]:
        try:
            await page.wait_for_selector(wait_sel, timeout=4000)
            break
        except Exception:
            continue
    else:
        await page.wait_for_timeout(1500)

    # Scroll del modal para cargar contenido lazy
    try:
        scroll_el_handle = await page.evaluate_handle("""() => {
            const dialog = document.querySelector('#dlx-dialog-window');
            if (!dialog) return dialog;
            const candidates = Array.from(dialog.querySelectorAll('*'));
            for (const el of candidates) {
                const style = getComputedStyle(el);
                if (el.scrollHeight > el.clientHeight + 10 &&
                    (style.overflowY === 'auto' || style.overflowY === 'scroll')) {
                    return el;
                }
            }
            return dialog;
        }""")
        prev_height = -1
        for _ in range(20):
            height = await scroll_el_handle.evaluate("el => el.scrollHeight")
            await scroll_el_handle.evaluate("el => el.scrollTop = el.scrollHeight")
            await page.wait_for_timeout(300)
            if height == prev_height:
                break
            prev_height = height
    except Exception:
        pass

    # Extraer campos estructurados via JS usando los selectores confirmados
    try:
        structured = await page.evaluate("""() => {
            const result = { header: {}, items: [], status: '' };

            // Status
            const statusEl = document.querySelector('dlx-status-label span');
            if (statusEl) result.status = statusEl.textContent.trim();

            // Header: dlx-field-report-two-columns — pares span key/value
            const headerSpans = [...document.querySelectorAll(
                'dlx-field-report-two-columns span'
            )];
            for (let i = 0; i < headerSpans.length - 1; i += 2) {
                const key = headerSpans[i].textContent.trim();
                const val = headerSpans[i+1].textContent.trim();
                if (key && val) result.header[key] = val;
            }

            // Form items: dlx-checklist-report-items
            const itemRows = document.querySelectorAll(
                'dlx-checklist-report-items > div.d-flex.flex-row'
            );
            for (const row of itemRows) {
                const keyCol = row.querySelector('.keyColumn');
                const valueCol = row.children[1];
                if (!keyCol) continue;

                // Nombre del campo: primer texto de texto hoja (sin "Changed by")
                const leafTexts = [...keyCol.querySelectorAll('*')]
                    .filter(el => el.children.length === 0 && el.textContent.trim())
                    .map(el => el.textContent.trim())
                    .filter(t => !t.startsWith('Changed by'));
                const fieldName = leafTexts[0] || '';

                // Valor
                const fieldValue = valueCol ? valueCol.textContent.trim() : '';

                // Adjuntos
                const files = [...row.querySelectorAll('dlx-file-attachment-component')]
                    .map(fa => fa.textContent.trim()).filter(Boolean);

                // Audit trail
                const auditMatch = keyCol.textContent.match(
                    /Changed by (.+?),\\s*(\\w+ \\d+ \\d+)/
                );
                const audit = auditMatch
                    ? { by: auditMatch[1].trim(), at: auditMatch[2].trim() }
                    : null;

                result.items.push({ fieldName, fieldValue, files, audit });
            }

            return result;
        }""")

        # Construir raw_text a partir de los datos estructurados
        lines = []
        if structured.get("status"):
            lines.append(f"Status: {structured['status']}")
        for k, v in structured.get("header", {}).items():
            lines.append(f"{k}: {v}")
        for item in structured.get("items", []):
            if item["fieldName"]:
                lines.append(f"{item['fieldName']}: {item['fieldValue']}")
                if item["files"]:
                    lines.append(f"  Adjuntos: {', '.join(item['files'])}")

        raw_text = "\n".join(lines) if lines else ""

        # Si no se extrajo nada estructurado, fallback a inner_text completo
        if not raw_text:
            raw_text = await page.locator(SEL["dialog"]).inner_text()

        # Adjuntos normalizados
        attachments = []
        for item in structured.get("items", []):
            for fname in item.get("files", []):
                attachments.append({
                    "filename": fname,
                    "context": item.get("fieldName", ""),
                })

    except Exception as e:
        print(f"    [warn] read_modal structured: {e}")
        raw_text = await page.locator(SEL["dialog"]).inner_text()
        attachments = await extract_modal_attachments(page)

    return raw_text, attachments


async def close_modal(page: Page):
    """Cierra el modal abierto. Usa data-cy='dialog-close-cross' (confirmado por DOM)."""
    try:
        close_btn = page.locator('[data-cy="dialog-close-cross"]')
        if await close_btn.count() > 0:
            await close_btn.first.click()
            await page.wait_for_timeout(400)
            return
    except Exception:
        pass
    try:
        # Fallback: aria-label close
        close_btn = page.locator(
            f"{SEL['dialog']} button[aria-label='close'], "
            f"{SEL['dialog']} button[aria-label='Close']"
        )
        if await close_btn.count() > 0:
            await close_btn.first.click()
            await page.wait_for_timeout(400)
            return
    except Exception:
        pass
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(400)


# ── Detectar tipo de registro ──────────────────────────────────────────────────

def detect_record_type(number: str) -> str:
    if not number:
        return "UNKNOWN"
    n = number.strip()
    if n.startswith("QIC-"):
        return "QIC"
    if n.startswith("Q-WIR-"):
        return "WIR"
    if n.startswith("Q-TA-"):
        return "Q-TA"
    if n.startswith("F-Issue"):
        return "F-Issue"
    if n.startswith("Q-MIR-"):
        return "MIR"
    if n.startswith("Q-MAR-"):
        return "MAR"
    if n.startswith("CO-FCR-"):
        return "CO-FCR"
    return "UNKNOWN"


# ── Guardar en SQLite ──────────────────────────────────────────────────────────

def save_checklist_row(conn: sqlite3.Connection, row: dict, folder: str, workflow: str = ""):
    """Guarda una fila de la tabla de checklists (sin detalle)."""
    number = row.get("No.", "")
    if not number:
        return
    record_type = detect_record_type(number)
    now = datetime.now().isoformat()

    try:
        linked_raw = row.get("Linked tasks", "0")
        linked_count = int(re.search(r"\d+", linked_raw).group()) if re.search(r"\d+", linked_raw) else 0
    except Exception:
        linked_count = 0

    # Extraer campos del Values group (disponibles tras ensure_values_columns)
    area_val       = row.get("Area", "")
    d1_val         = row.get("D1 - Completed records received", "") or row.get("D1", "")
    d1_comment_val = row.get("D1 - Completed records received (Comment)", "")
    chainage_val   = row.get("Chainage", "")
    obs_val        = row.get("OBS", "")
    reference_val  = row.get("Drawing", "") or row.get("Road number/Structure number", "")

    # Guardar todas las columnas de la tabla como JSON (captura campos futuros o variantes)
    skip_meta = {"_row_index", "No.", "Workflow", "Status", "SotraLink Area (1-11)",
                 "Work package", "Created by", "Date created", "Modified by",
                 "Date modified", "Linked tasks"}
    values_json_val = json.dumps(
        {k: v for k, v in row.items() if k not in skip_meta and v},
        ensure_ascii=False
    )

    # ¿Esta fila incluye columnas del grupo Values?
    # Si sí → los campos vacíos son legítimamente vacíos en Dalux → sobrescribir.
    # Si no → la columna no existía en la tabla → preservar con COALESCE.
    VALUES_KEYS = {"Area", "D1", "D1 - Completed records received",
                   "Chainage", "OBS", "Drawing",
                   "Road number/Structure number", "Inspection plan"}
    has_values = bool(VALUES_KEYS & set(row.keys()))

    hv = 1 if has_values else 0
    conn.execute(f"""
        INSERT INTO checklists
            (number, type, workflow, folder, status, sotralink_area, area_usuario,
             work_package, created_by, created_date, modified_by, modified_date,
             linked_tasks_count, d1_status, d1_comment, values_json, chainage, obs, reference, scraped_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(number) DO UPDATE SET
            workflow           = COALESCE(NULLIF(excluded.workflow,''),       workflow),
            status             = COALESCE(NULLIF(excluded.status,''),        status),
            sotralink_area     = COALESCE(NULLIF(excluded.sotralink_area,''), sotralink_area),
            modified_date      = COALESCE(NULLIF(excluded.modified_date,''), modified_date),
            linked_tasks_count = excluded.linked_tasks_count,
            scraped_at         = excluded.scraped_at,
            area_usuario  = CASE WHEN {hv}=1
                                 THEN excluded.area_usuario
                                 ELSE COALESCE(NULLIF(excluded.area_usuario,''), area_usuario) END,
            d1_status     = CASE WHEN {hv}=1
                                 THEN excluded.d1_status
                                 ELSE COALESCE(NULLIF(excluded.d1_status,''), d1_status) END,
            d1_comment    = CASE WHEN {hv}=1
                                 THEN excluded.d1_comment
                                 ELSE COALESCE(NULLIF(excluded.d1_comment,''), d1_comment) END,
            values_json   = CASE WHEN {hv}=1
                                 THEN excluded.values_json
                                 ELSE COALESCE(NULLIF(excluded.values_json,'{{}}'), values_json) END,
            chainage      = CASE WHEN {hv}=1
                                 THEN excluded.chainage
                                 ELSE COALESCE(NULLIF(excluded.chainage,''), chainage) END,
            obs           = CASE WHEN {hv}=1
                                 THEN excluded.obs
                                 ELSE COALESCE(NULLIF(excluded.obs,''), obs) END,
            reference     = CASE WHEN {hv}=1
                                 THEN excluded.reference
                                 ELSE COALESCE(NULLIF(excluded.reference,''), reference) END
    """, (
        number,
        record_type,
        workflow or row.get("Workflow", ""),
        folder,
        row.get("Status", ""),
        row.get("SotraLink Area (1-11)", ""),
        area_val,
        row.get("Work package", ""),
        row.get("Created by", ""),
        row.get("Date created", ""),
        row.get("Modified by", ""),
        row.get("Date modified", ""),
        linked_count,
        d1_val,
        d1_comment_val,
        values_json_val,
        chainage_val,
        obs_val,
        reference_val,
        now,
    ))


def _get(row: dict, *keys: str, default: str = "") -> str:
    """Busca la primera clave que exista en row, con fallback."""
    for k in keys:
        v = row.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return default


def save_task_row(conn: sqlite3.Connection, row: dict):
    """
    Guarda una fila de la tabla de tasks.
    Maneja variantes de nombres de columna entre filtros distintos:
    - SotraLink Area (1-11) / Inspection Location - select area
    - Workflow / Checklist
    - Date created / Inspection date &Time
    - Description / Subject
    - Responsible person / Responsible
    """
    number = row.get("No.", "")
    if not number:
        return
    record_type = detect_record_type(number)
    now = datetime.now().isoformat()

    sotralink_area = _get(row,
        "SotraLink Area (1-11)",
        "Inspection Location - select area",
        "Area",
    )
    workflow = _get(row,
        "Workflow",
        "Checklist",
        "Work package",
    )
    inspection_dt = _get(row,
        "Inspection date &Time",
        "Inspection date & time",
        "Inspection date",
        "Date inspection",
    )
    description = _get(row,
        "Subject",
        "Description",
        "Title",
    )
    responsible = _get(row,
        "Responsible",
        "Responsible person",
        "Assigned to",
    )
    task_type_col = _get(row, "Type")  # WIR, F-Issue, etc. (a veces viene en columna)

    # Si el tipo de columna contradice el prefijo del número, usar el número
    if task_type_col and record_type == "UNKNOWN":
        record_type = task_type_col

    conn.execute("""
        INSERT INTO tasks
            (number, type, status, sotralink_area, workflow, work_package,
             created_by, created_date, inspection_datetime, description, responsible,
             scraped_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(number) DO UPDATE SET
            status=excluded.status,
            sotralink_area=COALESCE(NULLIF(excluded.sotralink_area,''), sotralink_area),
            workflow=COALESCE(NULLIF(excluded.workflow,''), workflow),
            inspection_datetime=COALESCE(NULLIF(excluded.inspection_datetime,''), inspection_datetime),
            description=COALESCE(NULLIF(excluded.description,''), description),
            responsible=COALESCE(NULLIF(excluded.responsible,''), responsible),
            scraped_at=excluded.scraped_at
    """, (
        number,
        record_type,
        _get(row, "Status"),
        sotralink_area,
        workflow,
        _get(row, "Work package", "Work Package"),
        _get(row, "Created by", "Created By"),
        _get(row, "Date created", "Date Created"),
        inspection_dt,
        description,
        responsible,
        now,
    ))


def save_detail(conn: sqlite3.Connection, number: str, raw_text: str,
                fields: dict, attachments: list[dict], detail_url: str = ""):
    """Actualiza los campos de detalle de un registro ya existente."""
    record_type = detect_record_type(number)
    table       = "checklists" if record_type in ("QIC", "MIR", "MAR") else "tasks"
    now         = datetime.now().isoformat()

    att_json = json.dumps([a["filename"] for a in attachments], ensure_ascii=False)

    if table == "checklists":
        conn.execute("""
            UPDATE checklists SET
                area_usuario=COALESCE(?,area_usuario),
                reference=COALESCE(?,reference),
                chainage=COALESCE(?,chainage),
                obs=COALESCE(?,obs),
                obs_metadata=COALESCE(?,obs_metadata),
                works_performed_by=COALESCE(?,works_performed_by),
                d1_status=COALESCE(?,d1_status),
                itp_code=COALESCE(?,itp_code),
                detail_url=COALESCE(NULLIF(?,\"\"),detail_url),
                raw_text=?,
                attachments=?,
                scraped_at=?
            WHERE number=?
        """, (
            fields.get("area_usuario"),
            fields.get("reference"),
            fields.get("chainage"),
            fields.get("obs"),
            fields.get("obs_metadata"),
            fields.get("works_performed_by"),
            fields.get("d1_status"),
            fields.get("itp_code"),
            detail_url,
            raw_text[:50000],
            att_json,
            now,
            number,
        ))
    else:
        conn.execute("""
            UPDATE tasks SET
                title=COALESCE(?,title),
                description=COALESCE(?,description),
                reference=COALESCE(?,reference),
                area_project=COALESCE(?,area_project),
                discipline=COALESCE(?,discipline),
                severity=COALESCE(?,severity),
                raw_text=?,
                attachments=?,
                scraped_at=?
            WHERE number=?
        """, (
            fields.get("title"),
            fields.get("description"),
            fields.get("reference"),
            fields.get("area_project"),
            fields.get("discipline"),
            fields.get("severity"),
            raw_text[:50000],
            att_json,
            now,
            number,
        ))

    # Guardar adjuntos normalizados
    for att in attachments:
        conn.execute("""
            INSERT INTO attachments (parent_number, parent_type, filename, field_context, scraped_at)
            VALUES (?,?,?,?,?)
        """, (number, record_type, att["filename"], att.get("context", ""), now))

    conn.commit()


# ── Descubrir IDs de carpetas ──────────────────────────────────────────────────

async def discover_folder_ids(page: Page, conn: sqlite3.Connection):
    """
    Navega a /forms/all, espera el sidebar y hace click en cada carpeta QC
    para registrar su ID desde la URL resultante.
    """
    print("\n── Descubriendo IDs de carpetas QC ──")
    # Solo navegar si no estamos ya en la página correcta
    if BASE_URL not in page.url or "login" in page.url.lower():
        await page.goto(f"{BASE_URL}/forms/all")

    # Esperar a que cargue la página (sidebar Angular puede tardar)
    await page.wait_for_timeout(4000)

    # Imprimir todo el texto del sidebar para diagnóstico
    sidebar_text = ""
    for sel in ["[class*='side-bar']", "[class*='sidebar']", "nav", "[class*='tree']",
                "[class*='folder']", "[class*='menu']"]:
        els = await page.query_selector_all(sel)
        if els:
            for el in els[:3]:
                t = (await el.inner_text()).strip()[:300]
                if t:
                    sidebar_text += t + "\n"
            break

    if sidebar_text:
        print(f"  Sidebar detectado:\n{sidebar_text[:400]}\n")
    else:
        # Fallback: imprimir fragmento del body para ver qué cargó
        body = (await page.inner_text("body"))[:600]
        print(f"  [warn] Sidebar no encontrado. Body:\n{body}\n")

    # Buscar todos los elementos clickeables con texto de carpetas QC
    # Usar selector amplio: cualquier elemento con texto relevante
    discovered = {}
    candidates = await page.query_selector_all(
        "a, button, [role='treeitem'], [role='menuitem'], [class*='item'], [class*='node'], li"
    )

    print(f"  Candidatos encontrados: {len(candidates)}")

    for el in candidates:
        try:
            text = (await el.inner_text()).strip()
        except Exception:
            continue
        if not text or len(text) > 200:
            continue

        for folder_name in QC_FOLDERS_KNOWN:
            # El texto puede incluir contadores: "QC-Structures 346/1067"
            if folder_name.lower() in text.lower() and folder_name not in discovered:
                try:
                    print(f"  → Click en: {text[:60]}")
                    await el.click()
                    await page.wait_for_timeout(1200)
                    current_url = page.url
                    m = re.search(r"/(?:work-package|workflow)/(\d+)", current_url)
                    if m:
                        folder_id   = m.group(1)
                        folder_type = "work-package" if "work-package" in current_url else "workflow"
                        discovered[folder_name] = folder_id
                        print(f"  ✓ {folder_name}: {folder_type}/{folder_id}")
                        now = datetime.now().isoformat()
                        conn.execute("""
                            INSERT INTO folder_ids (name, folder_type, dalux_id, url, discovered_at)
                            VALUES (?,?,?,?,?)
                            ON CONFLICT(name) DO UPDATE SET dalux_id=excluded.dalux_id, url=excluded.url
                        """, (folder_name, folder_type, folder_id, current_url, now))
                        conn.commit()
                except Exception as e:
                    print(f"  [warn] {folder_name}: {e}")
                break

    # Añadir los conocidos
    for name, dalux_id in QC_FOLDERS_KNOWN.items():
        if dalux_id and name not in discovered:
            folder_type = "workflow" if "MIR" in name else "work-package"
            url = f"{BASE_URL}/forms/{folder_type}/{dalux_id}"
            conn.execute("""
                INSERT INTO folder_ids (name, folder_type, dalux_id, url, discovered_at)
                VALUES (?,?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET dalux_id=excluded.dalux_id
            """, (name, folder_type, dalux_id, url, datetime.now().isoformat()))
        conn.commit()

    print(f"  Total carpetas descubiertas: {len(discovered)}")
    return discovered


# ── Scrapers de lista ──────────────────────────────────────────────────────────

async def expand_sidebar_node(page: Page, node_locator) -> bool:
    """
    Expande un nodo del treeview de Dalux si no está ya expandido.
    Detecta estado por .open-rotation (expandido) / .closed-rotation (colapsado).
    """
    try:
        is_expanded = await node_locator.locator('.open-rotation').count() > 0
        if not is_expanded:
            await node_locator.locator('.mouse-hand').first().click()
            try:
                await node_locator.locator('.open-rotation').wait_for(
                    state='visible', timeout=5000
                )
            except Exception:
                await page.wait_for_timeout(1000)
        return True
    except Exception as e:
        print(f"  [warn] expand_sidebar_node: {e}")
        return False


async def expand_tasks_filters_tree(page: Page):
    """
    Expande en orden: Tasks → Saved filters → My filters.
    Usa íconos CSS confirmados por inspección DOM:
    - Tasks:         .dlx-ii-task-24
    - Saved/My flts: .dlx-ii-folder_filter-24 (.first() = bajo Tasks, .nth(1) = My filters)
    """
    print("  Expandiendo Tasks → Saved filters → My filters...")

    # 1. Tasks (único ícono dlx-ii-task-24 en el sidebar)
    tasks_node = page.locator('dlx-treeview-node').filter(
        has=page.locator('.dlx-ii-task-24')
    )
    await expand_sidebar_node(page, tasks_node)
    await page.wait_for_timeout(600)

    # 2. Saved filters (primer .dlx-ii-folder_filter-24 = bajo Tasks)
    saved_node = page.locator('dlx-treeview-node').filter(
        has=page.locator('.dlx-ii-folder_filter-24')
    ).first()
    await expand_sidebar_node(page, saved_node)
    await page.wait_for_timeout(600)

    # 3. My filters (segundo .dlx-ii-folder_filter-24 = bajo Saved filters)
    my_node = page.locator('dlx-treeview-node').filter(
        has=page.locator('.dlx-ii-folder_filter-24')
    ).nth(1)
    await expand_sidebar_node(page, my_node)
    await page.wait_for_timeout(600)
    print("  ✓ Árbol Tasks expandido")


async def discover_task_filter_ids(page: Page, conn: sqlite3.Connection) -> dict:
    """
    Expande Tasks → Saved filters → My filters en el sidebar y detecta los filtros guardados.
    Usa íconos CSS para navegar (sin ENTER manual, sin goto()).
    Retorna {nombre: filter_id}.
    """
    print("\n── Descubriendo saved filters / my filters de Tasks ──")
    found: dict = {}

    # Cargar los ya conocidos desde DB
    existing = conn.execute(
        "SELECT name, dalux_id FROM folder_ids WHERE folder_type='task_filter'"
    ).fetchall()
    for r in existing:
        found[r["name"]] = r["dalux_id"]
        print(f"  (ya conocido) '{r['name']}': {r['dalux_id']}")

    # Expandir árbol automáticamente vía íconos
    await expand_tasks_filters_tree(page)

    # Leer los nodos de filtro visibles (data-cy="tree-view-node-{nombre}")
    # Los filtros individuales son dlx-treeview-node bajo My filters
    # Después de expandir, capturar por URL al hacer click en cada uno
    filter_nodes = await page.evaluate("""() => {
        // Encontrar todos los dlx-treeview-node que NO son Tasks/Saved/My (son filtros hoja)
        const skipNames = ['Tasks', 'All tasks', 'Saved filters', 'My filters',
                           'Inbox', 'Ongoing', 'New', 'Approved', 'All checklists'];
        const nodes = document.querySelectorAll('dlx-treeview-node[data-cy^="tree-view-node-"]');
        return Array.from(nodes).map(n => {
            const cy   = n.getAttribute('data-cy') || '';
            const name = cy.replace('tree-view-node-', '');
            // Solo nodos que parezcan filtros de tasks (no carpetas QC)
            const hasTaskIcon    = !!n.querySelector('.dlx-ii-task-24');
            const hasFolderIcon  = !!n.querySelector('.dlx-ii-folder_filter-24,.dlx-ii-folder-24');
            const hasChecklistIcon = !!n.querySelector('.dlx-ii-checklist-24');
            return { name, cy, hasTaskIcon, hasFolderIcon, hasChecklistIcon };
        }).filter(n => n.name && !skipNames.some(s => n.name.toLowerCase().includes(s.toLowerCase())));
    }""")

    print(f"  Nodos candidatos: {len(filter_nodes)}")

    for node in filter_nodes:
        name = node["name"]
        if name in found:
            continue
        if node.get("hasChecklistIcon") or node.get("hasTaskIcon"):
            # Hacer click para capturar URL del filtro
            try:
                await page.locator(f'[data-cy="{node["cy"]}"]').first.click()
                await page.wait_for_timeout(800)
                url = page.url
                m   = re.search(r"/tasks/(\d+)", url)
                if m:
                    fid = m.group(1)
                    found[name] = fid
                    _save_filter(conn, name, fid, url)
                    print(f"  ✓ '{name}': {fid}")
            except Exception as e:
                print(f"  [warn] click {name}: {e}")

    print(f"\n  Total filtros: {len(found)}")
    for n, fid in found.items():
        print(f"    '{n}': {fid}")
    return found




def _save_filter(conn: sqlite3.Connection, name: str, fid: str, url: str):
    now = datetime.now().isoformat()
    conn.execute("""
        INSERT INTO folder_ids (name, folder_type, dalux_id, url, discovered_at)
        VALUES (?,?,?,?,?)
        ON CONFLICT(name) DO UPDATE SET dalux_id=excluded.dalux_id, url=excluded.url
    """, (name, "task_filter", fid, url, now))
    conn.commit()


async def scrape_tasks_by_filters(page: Page, conn: sqlite3.Connection):
    """
    Extrae WIRs, Q-TAs y F-Issues usando los saved filters '00 ALL *'.
    Si no se encuentran los filtros, cae en All Tasks como fallback.
    Navega directamente con goto() usando la URL del filtro (seguro — la sesión
    está en las cookies del perfil de Chrome persistente).
    """
    filter_ids = await discover_task_filter_ids(page, conn)

    if not filter_ids:
        print("  Fallback: usando All Tasks")
        await scrape_all_tasks(page, conn)
        return

    for filter_name, filter_id in filter_ids.items():
        print(f"\n── Scraping {filter_name} ──")
        started = datetime.now().isoformat()
        try:
            # Navegar via click en sidebar usando data-cy (confirmado por inspección DOM)
            found = await click_sidebar_item(page, filter_name)
            if not found:
                print(f"  [!] No encontré '{filter_name}' automáticamente.")
                print(f"      Haz click en '{filter_name}' en el sidebar de Dalux.")
                input(f"  > ENTER cuando estés en '{filter_name}': ")
            await page.wait_for_timeout(2000)

            current = page.url
            print(f"  URL actual: {current}")

            rows = await scrape_full_list(
                page, filter_name,
                sidebar_text="",   # ya navegamos
                folder_id="",
            )
            for row in rows:
                save_task_row(conn, row)
            conn.commit()
            print(f"  Guardadas {len(rows)} tasks")
            conn.execute(
                "INSERT INTO scrape_log (run_type,url,records,started_at,finished_at) VALUES (?,?,?,?,?)",
                (f"tasks_{filter_name}", page.url, len(rows), started, datetime.now().isoformat())
            )
            conn.commit()
        except Exception as e:
            print(f"  [ERROR] {filter_name}: {e}")
            conn.execute(
                "INSERT INTO scrape_log (run_type,url,records,started_at,finished_at,error) VALUES (?,?,?,?,?,?)",
                (f"tasks_{filter_name}", "", 0, started, datetime.now().isoformat(), str(e))
            )
            conn.commit()


def import_excel(filepath: str, record_type: str = "auto", db_path: Path = DB_PATH):
    """
    Importa un Excel exportado desde Dalux a SQLite.
    - Normaliza nombres de columnas
    - Upsert: no sobreescribe raw_text ni attachments del scraping
    - area_usuario = campo 'Area' del Excel (ingresado por usuario)
    - sotralink_area = campo 'SotraLink Area (1-11)' del Excel (sistema)
    """
    import pandas as pd

    conn = init_db(db_path)
    df = pd.read_excel(filepath)

    # Normalizar columnas: strip + mapa de equivalencias
    df.columns = [c.strip() for c in df.columns]
    COL_MAP = {
        "No.":                    "number",
        "Status":                 "status",
        "Workflow":               "workflow",
        "Work package":           "work_package",
        "SotraLink Area (1-11)":  "sotralink_area",
        "Area":                   "area_usuario",
        "Date created":           "created_date",
        "Created by":             "created_by",
        "Date modified":          "modified_date",
        "Modified by":            "modified_by",
        "Linked to":              "linked_tasks_count",
        "Drawing":                "reference",
        "Chainage":               "chainage",
        "GPS coordinate":         "gps",
        "Coordinates":            "coordinates",
    }
    df = df.rename(columns={k: v for k, v in COL_MAP.items() if k in df.columns})

    if "number" not in df.columns:
        print("[ERROR] La columna 'No.' no existe en el Excel")
        conn.close()
        return

    inserted = 0
    updated  = 0
    now = datetime.now().isoformat()

    for _, row in df.iterrows():
        number = str(row.get("number", "")).strip()
        if not number:
            continue

        rtype = record_type if record_type != "auto" else detect_record_type(number)
        table = "checklists" if rtype in ("QIC", "MIR", "MAR") else "tasks"

        existing = conn.execute(
            f"SELECT id FROM {table} WHERE number=?", (number,)
        ).fetchone()

        def val(col):
            v = row.get(col)
            if v is None or (isinstance(v, float) and pd.isna(v)):
                return None
            return str(v).strip() or None

        if existing:
            if table == "checklists":
                conn.execute("""
                    UPDATE checklists SET
                        status=COALESCE(?,status),
                        workflow=COALESCE(?,workflow),
                        work_package=COALESCE(?,work_package),
                        sotralink_area=COALESCE(?,sotralink_area),
                        area_usuario=COALESCE(?,area_usuario),
                        created_date=COALESCE(?,created_date),
                        modified_date=COALESCE(?,modified_date),
                        reference=COALESCE(?,reference),
                        chainage=COALESCE(?,chainage),
                        gps=COALESCE(?,gps),
                        coordinates=COALESCE(?,coordinates),
                        scraped_at=?
                    WHERE number=?
                """, (
                    val("status"), val("workflow"), val("work_package"),
                    val("sotralink_area"), val("area_usuario"),
                    val("created_date"), val("modified_date"),
                    val("reference"), val("chainage"), val("gps"), val("coordinates"),
                    now, number,
                ))
            else:
                conn.execute("""
                    UPDATE tasks SET
                        status=COALESCE(?,status),
                        workflow=COALESCE(?,workflow),
                        work_package=COALESCE(?,work_package),
                        sotralink_area=COALESCE(?,sotralink_area),
                        scraped_at=?
                    WHERE number=?
                """, (
                    val("status"), val("workflow"), val("work_package"),
                    val("sotralink_area"), now, number,
                ))
            updated += 1
        else:
            if table == "checklists":
                conn.execute("""
                    INSERT INTO checklists
                        (number,type,status,workflow,work_package,sotralink_area,
                         area_usuario,created_by,created_date,modified_by,modified_date,
                         reference,chainage,gps,coordinates,scraped_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (
                    number, rtype,
                    val("status"), val("workflow"), val("work_package"),
                    val("sotralink_area"), val("area_usuario"),
                    val("created_by"), val("created_date"),
                    val("modified_by"), val("modified_date"),
                    val("reference"), val("chainage"), val("gps"), val("coordinates"),
                    now,
                ))
            else:
                conn.execute("""
                    INSERT INTO tasks
                        (number,type,status,workflow,work_package,sotralink_area,
                         created_by,created_date,scraped_at)
                    VALUES (?,?,?,?,?,?,?,?,?)
                """, (
                    number, rtype,
                    val("status"), val("workflow"), val("work_package"),
                    val("sotralink_area"), val("created_by"), val("created_date"),
                    now,
                ))
            inserted += 1

    conn.commit()
    conn.close()
    print(f"✓ Excel importado: {inserted} nuevos, {updated} actualizados desde {filepath}")


async def scrape_all_tasks(page: Page, conn: sqlite3.Connection):
    """Extrae la lista completa de All Tasks via click en sidebar."""
    print("\n── Scraping All Tasks ──")
    started = datetime.now().isoformat()
    try:
        # "All Tasks" aparece en el sidebar de la sección Tasks
        rows = await scrape_full_list(page, "All Tasks", sidebar_text="All Tasks")
        for row in rows:
            save_task_row(conn, row)
        conn.commit()
        print(f"  Guardadas {len(rows)} tasks en SQLite")
        conn.execute(
            "INSERT INTO scrape_log (run_type,url,records,started_at,finished_at) VALUES (?,?,?,?,?)",
            ("tasks_list", page.url, len(rows), started, datetime.now().isoformat())
        )
        conn.commit()
    except Exception as e:
        print(f"  [ERROR] {e}")
        conn.execute(
            "INSERT INTO scrape_log (run_type,url,records,started_at,finished_at,error) VALUES (?,?,?,?,?,?)",
            ("tasks_list", "", 0, started, datetime.now().isoformat(), str(e))
        )
        conn.commit()


async def get_tree_children(page: Page, parent_cy: str) -> list[dict]:
    """
    Expande un nodo del sidebar y retorna sus hijos directos.
    Cada hijo: {name, data_cy, node_type: 'checklist'|'folder'|'mir'}

    En Dalux (Angular), los hijos NO están dentro del dlx-treeview-node padre,
    sino en un dlx-treeview-nodes hermano que aparece tras el click de expansión.
    Estrategias en orden:
    1. nextElementSibling del wrapper del padre
    2. dlx-treeview-nodes hermano buscando hacia adelante en el DOM
    3. Snapshot antes/después del click para detectar nodos nuevos
    """
    # Leer todos los data-cy visibles ANTES de expandir
    before = set(await page.evaluate("""() =>
        [...document.querySelectorAll('[data-cy^="tree-view-node-"]')]
        .map(el => el.getAttribute('data-cy'))
    """))

    # Expandir el nodo padre
    try:
        el = page.locator(f'[data-cy="{parent_cy}"]').first
        if await el.count() > 0:
            await el.click()
            await page.wait_for_timeout(1200)
    except Exception:
        pass

    # Intentar estrategia DOM estructural primero
    children = await page.evaluate(f"""() => {{
        const parentNode = document.querySelector('[data-cy="{parent_cy}"]');
        if (!parentNode) return null;

        // Estrategia 1: children container como hermano del wrapper del padre
        // Estructura típica: div > [dlx-treeview-node, dlx-treeview-nodes-sibling]
        let childContainer = null;
        const wrapper = parentNode.parentElement;
        if (wrapper) {{
            // Buscar el primer dlx-treeview-nodes hermano después del parentNode
            let sib = parentNode.nextElementSibling;
            while (sib) {{
                if (sib.tagName.toLowerCase() === 'dlx-treeview-nodes') {{
                    childContainer = sib;
                    break;
                }}
                sib = sib.nextElementSibling;
            }}
            // También buscar en hijos del wrapper
            if (!childContainer) {{
                childContainer = wrapper.querySelector(':scope > dlx-treeview-nodes');
            }}
        }}

        // Estrategia 2: buscar dentro del parentNode (por si está anidado)
        if (!childContainer) {{
            childContainer = parentNode.querySelector('dlx-treeview-nodes');
        }}

        if (!childContainer) return null;  // null = no encontrado por DOM

        const childNodes = childContainer.querySelectorAll(
            ':scope > div > dlx-treeview-node, :scope > dlx-treeview-node'
        );
        if (childNodes.length === 0) return null;

        return Array.from(childNodes).map(node => {{
            const cy   = node.getAttribute('data-cy') || '';
            const name = cy.replace('tree-view-node-', '');
            const hasChecklist = !!node.querySelector(
                '[class*="dlx-ii-checklist"], [class*="checklist-24"]'
            );
            const isMir = name.startsWith('MIR');
            const nodeType = hasChecklist ? 'checklist' : (isMir ? 'mir' : 'folder');
            const countMatch = (node.textContent || '').match(/(\\d+)\\/(\\d+)/);
            return {{ name, data_cy: cy, node_type: nodeType,
                      counts: countMatch ? countMatch[0] : '' }};
        }}).filter(n => n.data_cy && n.name);
    }}""")

    if children is not None:
        return children

    # Estrategia 3 — diff de snapshots: nodos nuevos tras el click = hijos
    after = await page.evaluate("""() =>
        [...document.querySelectorAll('[data-cy^="tree-view-node-"]')]
        .map(el => ({
            cy:   el.getAttribute('data-cy'),
            icon: (el.querySelector('[class*="checklist-24"],[class*="dlx-ii-checklist"]') ? 'checklist' : 'folder'),
            text: el.textContent || ''
        }))
    """)

    new_nodes = [n for n in after if n["cy"] not in before]
    result = []
    for n in new_nodes:
        name  = n["cy"].replace("tree-view-node-", "")
        isMir = name.startswith("MIR")
        ntype = n["icon"] if not isMir else "mir"
        cm    = re.search(r"(\d+)/(\d+)", n["text"])
        result.append({
            "name":      name,
            "data_cy":   n["cy"],
            "node_type": ntype,
            "counts":    cm.group(0) if cm else "",
        })
    return result


async def scrape_tree_recursive(page: Page, conn: sqlite3.Connection,
                                 node_cy: str, node_name: str,
                                 root_folder: str = "", depth: int = 0):
    """
    Navega recursivamente el sidebar y scrapea todos los nodos CHECKLIST hoja.

    Lógica:
    - node_type == 'checklist' → click + scrape + ensure_values_columns
    - node_type == 'mir'       → click + scrape como MIR (folder = nombre del MIR)
    - node_type == 'folder'    → expandir y recursar en hijos
    - sin hijos                → intentar scrape directo (puede ser checklist sin ícono)
    """
    indent = "  " * depth
    children = await get_tree_children(page, node_cy)

    if not children:
        # Nodo hoja sin hijos detectados — intentar scrape directo
        print(f"{indent}[hoja] {node_name}")
        await page.wait_for_timeout(500)
        has_table = await wait_for_table(page, timeout=8000)
        if has_table:
            folder_label = root_folder or node_name
            rows = await scrape_full_list(page, node_name, sidebar_text="")
            for row in rows:
                save_checklist_row(conn, row, folder_label, workflow=node_name)
            conn.commit()
            started = datetime.now().isoformat()
            conn.execute(
                "INSERT INTO scrape_log (run_type,url,records,started_at,finished_at) VALUES (?,?,?,?,?)",
                (f"checklist_{node_name}", page.url, len(rows), started, datetime.now().isoformat())
            )
            conn.commit()
            print(f"{indent}  ✓ {len(rows)} registros")
        return

    for child in children:
        child_name = child["name"]
        child_cy   = child["data_cy"]
        node_type  = child["node_type"]
        counts     = child.get("counts", "")
        icon       = "📋" if node_type == "checklist" else ("📄" if node_type == "mir" else "📁")
        print(f"{indent}{icon} {child_name}  {counts}")

        started = datetime.now().isoformat()

        if node_type == "checklist":
            # Nodo hoja scrapeable
            found = await click_by_cy(page, child_cy) or await click_sidebar_item(page, child_name)
            if not found:
                print(f"{indent}  [!] No encontré '{child_name}' — saltando")
                continue
            await page.wait_for_timeout(1000)
            has_table = await wait_for_table(page, timeout=8000)
            if not has_table:
                print(f"{indent}  [skip] sin tabla o vacía")
                continue
            folder_label = root_folder or node_name
            rows = await scrape_full_list(page, child_name, sidebar_text="")
            for row in rows:
                save_checklist_row(conn, row, folder_label, workflow=child_name)
            conn.commit()
            conn.execute(
                "INSERT INTO scrape_log (run_type,url,records,started_at,finished_at) VALUES (?,?,?,?,?)",
                (f"checklist_{child_name}", page.url, len(rows), started, datetime.now().isoformat())
            )
            conn.commit()
            print(f"{indent}  ✓ {len(rows)} registros guardados")

        elif node_type == "mir":
            # MIR — mismo flow que checklist pero folder = nombre del MIR
            found = await click_by_cy(page, child_cy) or await click_sidebar_item(page, child_name)
            if not found:
                print(f"{indent}  [!] No encontré '{child_name}' — saltando")
                continue
            await page.wait_for_timeout(1000)
            has_table = await wait_for_table(page, timeout=8000)
            if not has_table:
                print(f"{indent}  [skip] sin tabla o vacía")
                continue
            rows = await scrape_full_list(page, child_name, sidebar_text="")
            for row in rows:
                save_checklist_row(conn, row, child_name, workflow=child_name)
            conn.commit()
            conn.execute(
                "INSERT INTO scrape_log (run_type,url,records,started_at,finished_at) VALUES (?,?,?,?,?)",
                (f"mir_{child_name}", page.url, len(rows), started, datetime.now().isoformat())
            )
            conn.commit()
            print(f"{indent}  ✓ [MIR] {len(rows)} registros guardados")

        elif node_type == "folder":
            # Carpeta contenedora — expandir y recursar
            await scrape_tree_recursive(
                page, conn, child_cy, child_name,
                root_folder=root_folder or node_name,
                depth=depth + 1,
            )


async def run_test_columns(db_path: Path = DB_PATH):
    """
    Prueba rápida del column picker: scrape de UN solo checklist.
    Navega manualmente al checklist que quieras probar y presiona ENTER.
    Muestra qué columnas se activaron (Status, Area, D1) sin scrapear todo.
    """
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        input("\n  Navega manualmente al checklist que quieres probar y presiona ENTER: ")
        print(f"  URL: {page.url}")

        has_table = await wait_for_table(page)
        if not has_table:
            print("  [!] No se detectó tabla con datos.")
            return

        total, _ = await get_pagination_info(page)
        print(f"  Total registros: {total}")

        await ensure_values_columns(page)

        headers   = await read_table_headers(page)
        hvals2    = list(headers.values())
        d1_cols   = [h for h in hvals2 if "D1" in h]
        area_cols = [h for h in hvals2 if h.lower() == "area"]
        status_col = "Status" in hvals2

        print(f"\n  ── Resultado column picker ──")
        print(f"  Status  : {'✓ presente' if status_col else '✗ AUSENTE'}")
        print(f"  Area    : {area_cols if area_cols else '✗ AUSENTE'}")
        print(f"  D1      : {d1_cols if d1_cols else '✗ AUSENTE'}")
        print(f"  Todas las columnas ({len(headers)}): {hvals2}")
        print(f"\n  ── Mapa col_num → nombre (primeros 20) ──")
        for col_num, name in sorted(headers.items())[:20]:
            print(f"    col {col_num:3d} → {name!r}")
        d1_entries = {k: v for k, v in headers.items() if "D1" in v}
        if d1_entries:
            print(f"\n  ── Columnas D1 en mapa ──")
            for col_num, name in sorted(d1_entries.items()):
                print(f"    col {col_num:3d} → {name!r}")

        # Leer filas como muestra
        rows = await read_table_rows(page, headers)
        print(f"\n  ── {len(rows)} filas leídas ──")

        # Buscar primera fila con D1
        d1_key = next((h for h in headers.values() if h.startswith("D1 - Completed records received") and "(Comment)" not in h), None)
        row_with_d1 = next((r for r in rows if r.get(d1_key)), None) if d1_key else None

        sample = row_with_d1 or (rows[0] if rows else None)
        label  = f"Primera fila con D1 ({row_with_d1.get('No.','?')})" if row_with_d1 else "Primera fila (sin D1)"
        if sample:
            print(f"\n  ── {label} ──")
            for k, v in sample.items():
                if v and k != "_row_index":
                    print(f"    {k}: {v!r}")

        # Estadísticas D1
        if d1_key:
            with_d1 = sum(1 for r in rows if r.get(d1_key))
            print(f"\n  D1 presente en {with_d1}/{len(rows)} filas leídas")
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_qc_recursive(db_path: Path = DB_PATH, root_node: str = "QC-Structures",
                            include_mir: bool = False):
    """
    Scrapea recursivamente desde un nodo raíz del sidebar.
    root_node: nombre exacto del nodo (data-cy="tree-view-node-{root_node}")
    include_mir: si True, también scrapea nodos MIR encontrados dentro del árbol
    """
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        root_cy = f"tree-view-node-{root_node}"
        print(f"\n── Scrape recursivo desde '{root_node}' ──")

        # Navegar al nodo raíz primero
        found = await click_sidebar_item(page, root_node)
        if not found:
            print(f"  [!] No encontré '{root_node}' en el sidebar.")
            input("  Navega manualmente y presiona ENTER: ")

        await scrape_tree_recursive(page, conn, root_cy, root_node)

    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def scrape_checklist_folder(page: Page, conn: sqlite3.Connection,
                                   folder_name: str, folder_id: str = "", folder_type: str = "work-package"):
    """Extrae la lista de checklists de una carpeta via click en sidebar (por ID si disponible)."""
    print(f"\n── Scraping {folder_name} ──")
    started = datetime.now().isoformat()
    try:
        rows = await scrape_full_list(page, folder_name, sidebar_text=folder_name, folder_id=folder_id)
        for row in rows:
            save_checklist_row(conn, row, folder_name, workflow=folder_name)
        conn.commit()
        print(f"  Guardados {len(rows)} registros")
        conn.execute(
            "INSERT INTO scrape_log (run_type,url,records,started_at,finished_at) VALUES (?,?,?,?,?)",
            (f"checklist_{folder_name}", page.url, len(rows), started, datetime.now().isoformat())
        )
        conn.commit()
    except Exception as e:
        print(f"  [ERROR] {e}")
        conn.execute(
            "INSERT INTO scrape_log (run_type,url,records,started_at,error) VALUES (?,?,?,?,?)",
            (f"checklist_{folder_name}", "", 0, started, str(e))
        )
        conn.commit()


# ── Scraper de detalle ─────────────────────────────────────────────────────────

async def scrape_details_for_query(page: Page, conn: sqlite3.Connection,
                                    sql_query: str, limit: int = 50):
    """
    Dado un SQL que devuelve registros con columna 'number',
    abre el detalle de cada uno en Dalux y guarda los campos.
    """
    rows = conn.execute(sql_query).fetchall()
    numbers = [r["number"] for r in rows]
    print(f"\n── Scraping detalle para {len(numbers)} registros (límite: {limit}) ──")

    processed = 0
    for number in numbers[:limit]:
        record_type = detect_record_type(number)
        print(f"  [{processed+1}/{min(len(numbers), limit)}] {number} ({record_type})")

        try:
            # Navegar via sidebar según el tipo de registro
            if record_type in ("WIR", "Q-TA", "F-Issue", "CO-FCR"):
                await click_sidebar_item(page, "All Tasks")
            elif record_type == "MIR":
                await click_sidebar_item(page, "MIR - SLCJV")
            else:
                # QIC — click en la carpeta correcta del sidebar
                folder_row = conn.execute(
                    "SELECT name FROM folder_ids WHERE number LIKE name || '%' LIMIT 1"
                ).fetchone()
                folder_name = folder_row["name"] if folder_row else "All Checklists"
                found_sidebar = await click_sidebar_item(page, folder_name)
                if not found_sidebar:
                    print(f"    Navega manualmente a la carpeta de {number} y presiona ENTER")
                    input("  > ENTER: ")

            await wait_for_table(page)

            # Buscar la fila del número
            found = False
            rows_visible = await page.query_selector_all(SEL["row"])
            for row_el in rows_visible:
                cells = await row_el.query_selector_all(SEL["cell"])
                for cell in cells:
                    txt = (await cell.inner_text()).strip()
                    if txt == number:
                        await row_el.click()
                        await page.wait_for_timeout(300)
                        view_btn = page.locator(SEL["view_btn"])
                        if await view_btn.count() > 0:
                            await view_btn.first.click()
                        else:
                            await row_el.dblclick()
                        found = True
                        break
                if found:
                    break

            if not found:
                print(f"    [skip] Fila no visible en página actual")
                continue

            detail_url = page.url
            raw_text, attachments = await read_modal_content(page)
            fields = parse_modal_text(raw_text, record_type)
            save_detail(conn, number, raw_text, fields, attachments, detail_url)
            await close_modal(page)
            processed += 1
            await page.wait_for_timeout(200)

        except Exception as e:
            print(f"    [ERROR] {number}: {e}")
            try:
                await close_modal(page)
            except Exception:
                pass

    print(f"  Detalles guardados: {processed}")


# ── Comandos principales ───────────────────────────────────────────────────────

async def run_tasks(db_path: Path = DB_PATH):
    """Scraping de tasks usando saved filters (F-Issues, Q-TAs, WIRs)."""
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        await scrape_tasks_by_filters(page, conn)
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_all_tasks(db_path: Path = DB_PATH):
    """Scraping de All Tasks completo (13000+ registros)."""
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        await scrape_all_tasks(page, conn)
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_qc_structures(db_path: Path = DB_PATH):
    """Scraping de QC-Structures (solo lista)."""
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        await scrape_checklist_folder(page, conn, "QC-Structures", folder_id=QC_FOLDERS_KNOWN.get("QC-Structures"))
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_mir_slcjv(db_path: Path = DB_PATH):
    """Scraping de MIR-SLCJV (solo lista)."""
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        await scrape_checklist_folder(page, conn, "MIR - SLCJV", folder_id=QC_FOLDERS_KNOWN.get("MIR - SLCJV"))
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_discover(db_path: Path = DB_PATH):
    """Descubrir IDs de todas las carpetas QC del sidebar."""
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        await discover_folder_ids(page, conn)
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_discover_tasks(db_path: Path = DB_PATH):
    """
    Descubrir saved filters / my filters de Tasks.
    Navega a la sección de Tasks, escanea el sidebar y guarda todos los filtros.
    """
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        filters = await discover_task_filter_ids(page, conn)
        if filters:
            print(f"\n✓ {len(filters)} filtros guardados en folder_ids")
        else:
            print("\n[!] No se encontraron filtros — verifica que estás en la sección Tasks del sidebar")
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_test_tasks(db_path: Path = DB_PATH):
    """
    Prueba de extracción de tasks:
    1. Descubre saved filters / my filters en el sidebar de Tasks
    2. Extrae hasta 30 registros del primer filtro encontrado
    3. Muestra resumen de lo que capturó
    """
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        print("\n── PASO 1: Descubrir filtros ──")
        filters = await discover_task_filter_ids(page, conn)

        if not filters:
            print("\n[!] No se encontraron saved filters.")
            print("    Verifica que estás en la sección Tasks del sidebar y que tienes filtros guardados.")
            return

        print(f"\n── PASO 2: Probar extracción del primer filtro ──")
        filter_name, filter_id = next(iter(filters.items()))
        print(f"  Usando: '{filter_name}' (id={filter_id})")

        rows = await scrape_full_list(
            page, filter_name,
            sidebar_text=filter_name,
            folder_id=filter_id,
            total_override=30,
        )

        print(f"\n── PASO 3: Resultados ──")
        print(f"  Registros extraídos: {len(rows)}")
        if rows:
            print(f"  Columnas detectadas: {list(rows[0].keys())}")
            print(f"\n  Primeros 5 registros:")
            for r in rows[:5]:
                num    = r.get("No.", "?")
                status = r.get("Status", "?")
                area   = r.get("SotraLink Area (1-11)", "?")
                wf     = r.get("Workflow", "?")[:40]
                print(f"    {num:<20} {status:<15} {area:<25} {wf}")

            for row in rows:
                save_task_row(conn, row)
            conn.commit()
            print(f"\n  ✓ {len(rows)} registros guardados en tasks")

        if len(filters) > 1:
            print(f"\n  Otros filtros disponibles (no scrapeados en este test):")
            for name in list(filters.keys())[1:]:
                print(f"    - {name}: {filters[name]}")

    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_details_active(db_path: Path = DB_PATH, limit: int = 50):
    """
    Abre el detalle de registros prioritarios:
    - Tasks con status Ongoing/Inbox
    - QICs con linked_tasks_count > 0
    """
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        await scrape_details_for_query(
            page, conn,
            "SELECT number FROM tasks WHERE status IN ('Ongoing','Inbox') AND raw_text IS NULL",
            limit
        )
        await scrape_details_for_query(
            page, conn,
            "SELECT number FROM checklists WHERE linked_tasks_count > 0 AND raw_text IS NULL",
            limit
        )
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def scrape_folder_details(page: Page, conn: sqlite3.Connection,
                                folder_name: str, folder_id: str = "",
                                skip_existing: bool = True):
    """
    Navega a una carpeta QC y abre el modal de cada formulario página por página.
    Estrategia eficiente: misma carpeta, sin saltar entre secciones.
    skip_existing=True omite registros que ya tienen raw_text en la DB.
    """
    print(f"\n── Detalle: {folder_name} ──")

    # Navegar a la carpeta via click en sidebar
    found = await click_sidebar_item(page, folder_name, folder_id=folder_id)
    if not found:
        print(f"  [!] No encontré '{folder_name}' en el sidebar. Navega manualmente y presiona ENTER.")
        input("  > ENTER: ")
    await page.wait_for_timeout(1000)

    has_table = await wait_for_table(page)
    if not has_table:
        print(f"  [skip] {folder_name} está vacía.")
        return

    headers    = await read_table_headers(page)
    total, _   = await get_pagination_info(page)
    print(f"  Total registros: {total}")

    page_num   = 1
    processed  = 0
    skipped    = 0

    while True:
        rows = await page.query_selector_all(SEL["row"])

        for row_el in rows:
            # Leer el número de registro de la fila
            cells = await row_el.query_selector_all(SEL["cell"])
            number = ""
            for i, cell in enumerate(cells):
                txt = (await cell.inner_text()).strip()
                if headers.get(i) == "No.":
                    number = txt
                    break
                # Fallback: detectar por prefijo
                if detect_record_type(txt) != "UNKNOWN":
                    number = txt
                    break

            if not number:
                continue

            # Saltar si ya tiene detalle
            if skip_existing:
                existing = conn.execute(
                    "SELECT raw_text FROM checklists WHERE number=? AND raw_text IS NOT NULL "
                    "UNION SELECT raw_text FROM tasks WHERE number=? AND raw_text IS NOT NULL",
                    (number, number)
                ).fetchone()
                if existing:
                    skipped += 1
                    continue

            # Abrir el modal
            try:
                await close_side_panel(page)
                await row_el.click()
                await page.wait_for_timeout(300)
                view_btn = page.locator(SEL["view_btn"])
                if await view_btn.count() > 0:
                    await view_btn.first.click()
                else:
                    await row_el.dblclick()

                raw_text, attachments = await read_modal_content(page)
                fields = parse_modal_text(raw_text, detect_record_type(number))
                save_detail(conn, number, raw_text, fields, attachments)
                await close_modal(page)
                processed += 1

                if processed % 10 == 0:
                    print(f"  Página {page_num}: {processed} procesados, {skipped} ya existían")

            except Exception as e:
                print(f"  [warn] {number}: {e}")
                try:
                    await close_modal(page)
                except Exception:
                    pass

        # Siguiente página
        await close_side_panel(page)
        has_next = await go_next_page(page)
        if not has_next:
            break
        page_num += 1
        has_table = await wait_for_table(page)
        if not has_table:
            break

    print(f"  ✓ {folder_name}: {processed} detalles extraídos, {skipped} ya existían")


async def run_qc_details(db_path: Path = DB_PATH):
    """
    Extrae el contenido completo (modal) de todos los formularios QC.
    Procesa carpeta por carpeta, página por página — sin saltos de navegación.
    Omite registros que ya fueron procesados (reanudable si se interrumpe).
    """
    conn  = init_db(db_path)
    pw, ctx, page = await create_browser()

    # Leer carpetas QC de la DB (descubiertas previamente)
    folders = conn.execute(
        "SELECT name, dalux_id, folder_type FROM folder_ids "
        "WHERE name LIKE 'QC-%' OR name LIKE 'MIR%' ORDER BY name"
    ).fetchall()

    if not folders:
        # Fallback a los conocidos
        folders = [
            (k, v, "work-package") for k, v in QC_FOLDERS_KNOWN.items() if v
        ]
        print("  [!] No hay carpetas en DB. Corre 'discover' primero para mapearlas todas.")

    print(f"\n  Carpetas a procesar: {len(folders)}")
    for f in folders:
        name = f[0] if isinstance(f, (list, tuple)) else f["name"]
        did  = f[1] if isinstance(f, (list, tuple)) else f["dalux_id"]
        print(f"    - {name} (ID: {did})")

    try:
        for f in folders:
            name = f[0] if isinstance(f, (list, tuple)) else f["name"]
            did  = f[1] if isinstance(f, (list, tuple)) else f["dalux_id"]
            await scrape_folder_details(page, conn, name, folder_id=did or "")
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


    """Ejecución completa: discover → tasks → QC-Structures → MIR-SLCJV."""
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        await discover_folder_ids(page, conn)
        await scrape_all_tasks(page, conn)
        await scrape_checklist_folder(page, conn, "QC-Structures", QC_FOLDERS_KNOWN.get("QC-Structures"))
        await scrape_checklist_folder(page, conn, "MIR - SLCJV", QC_FOLDERS_KNOWN.get("MIR - SLCJV"), "workflow")
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_test_folder(folder_text: str, detail_limit: int = 10, db_path: Path = DB_PATH):
    """
    Prueba de extracción en una subfolder específica.
    1. Navega a la subfolder por texto del sidebar
    2. Extrae la lista completa con todas las columnas visibles
    3. Abre los primeros `detail_limit` modales para verificar el contenido
    Uso: py dalux_sync.py test "128-QIC Structural Concrete Works"
    """
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        print(f"\n── TEST: '{folder_text}' (primeros {detail_limit} modales) ──")

        # Si la carpeta parece ser subcarpeta de QC-Structures, expandir primero
        parent = ""
        if any(x in folder_text for x in ["QIC", "Post Tension", "Waterproof", "Micropil",
                                            "Guardrail", "Bearing", "Concrete", "Steel",
                                            "Precast", "Piles", "Leveling", "Repair"]):
            parent = "QC-Structures"

        found = await click_sidebar_item(page, folder_text, parent_text=parent)
        if not found:
            print(f"  [!] No encontré '{folder_text}' en el sidebar.")
            print(f"      Navega manualmente a esa carpeta y presiona ENTER.")
            input("  > ENTER: ")
        await page.wait_for_timeout(1500)

        has_table = await wait_for_table(page)
        if not has_table:
            print("  [!] No se cargó la tabla.")
            return

        # Leer columnas disponibles
        headers = await read_table_headers(page)
        print(f"\n  Columnas disponibles ({len(headers)}):")
        for h in headers.values():
            print(f"    - {h}")

        total, _ = await get_pagination_info(page)
        print(f"\n  Total registros: {total}")

        # Extraer lista completa
        print("\n  Extrayendo lista...")
        all_rows = []
        page_num = 1
        seen = set()
        while True:
            rows = await read_table_rows(page, headers)
            for row in rows:
                num = row.get("No.", row.get("_row_index", ""))
                if num not in seen:
                    seen.add(num)
                    all_rows.append(row)
                    # Guardar en DB
                    rtype = detect_record_type(num)
                    if rtype in ("QIC", "MIR", "MAR"):
                        save_checklist_row(conn, row, folder_text)
                    else:
                        save_task_row(conn, row)
            conn.commit()
            print(f"  Página {page_num}: {len(all_rows)} registros acumulados")
            if total and len(all_rows) >= total:
                break
            await close_side_panel(page)
            has_next = await go_next_page(page)
            if not has_next:
                break
            page_num += 1
            await wait_for_table(page)

        print(f"\n  Lista guardada: {len(all_rows)} registros")

        # Abrir los primeros N modales para verificar contenido
        print(f"\n  Abriendo primeros {detail_limit} modales para verificar...")
        rows_el = await page.query_selector_all(SEL["row"])

        # Volver a la primera página si es necesario
        if page_num > 1:
            found = await click_sidebar_item(page, folder_text)
            if not found:
                input(f"  Navega a '{folder_text}' y presiona ENTER: ")
            await wait_for_table(page)
            rows_el = await page.query_selector_all(SEL["row"])

        processed = 0
        for row_el in rows_el[:detail_limit]:
            cells = await row_el.query_selector_all(SEL["cell"])
            number = ""
            for i, cell in enumerate(cells):
                txt = (await cell.inner_text()).strip()
                if headers.get(i) == "No.":
                    number = txt
                    break
                if detect_record_type(txt) != "UNKNOWN":
                    number = txt
                    break

            if not number:
                continue

            try:
                await close_side_panel(page)
                await row_el.click()
                await page.wait_for_timeout(300)
                view_btn = page.locator(SEL["view_btn"])
                if await view_btn.count() > 0:
                    await view_btn.first.click()
                else:
                    await row_el.dblclick()

                detail_url = page.url
                raw_text, attachments = await read_modal_content(page)
                fields = parse_modal_text(raw_text, detect_record_type(number))
                save_detail(conn, number, raw_text, fields, attachments, detail_url)

                print(f"\n  [{processed+1}] {number}")
                print(f"    Campos extraídos: {len(fields)}")
                for k, v in list(fields.items())[:8]:
                    print(f"      {k:<30} {str(v)[:60]}")
                if attachments:
                    print(f"    Adjuntos: {[a['filename'] for a in attachments[:5]]}")

                await close_modal(page)
                processed += 1

            except Exception as e:
                print(f"  [warn] {number}: {e}")
                try:
                    await close_modal(page)
                except Exception:
                    pass

        print(f"\n✓ Test completado: {len(all_rows)} en lista, {processed} modales verificados")
        print(f"  Datos guardados en {db_path}")

    finally:
        await ctx.close()
        await pw.stop()
        conn.close()



async def run_all_qc(db_path: Path = DB_PATH):
    """Scraping de todas las carpetas QC (sin tasks ni MIR)."""
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        discovered = await discover_folder_ids(page, conn)
        all_folders = {**QC_FOLDERS_KNOWN, **discovered}
        for folder_name, folder_id in all_folders.items():
            if "MIR" in folder_name:
                continue
            fid = folder_id or ""
            await scrape_checklist_folder(page, conn, folder_name, folder_id=fid)
    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_qc_full(db_path: Path = DB_PATH):
    """
    Scrapea todos los folders raíz del sidebar cuyo nombre empiece con 'QC'.
    Los descubre dinámicamente leyendo los data-cy del sidebar — no lista hardcodeada.
    """
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        # Leer todos los nodos raíz visibles del sidebar que empiecen con "QC"
        all_nodes = await page.evaluate("""() => {
            const nodes = document.querySelectorAll('[data-cy^="tree-view-node-QC"]');
            return Array.from(nodes).map(n => n.getAttribute('data-cy').replace('tree-view-node-', ''));
        }""")
        QC_EXCLUDE = {"QC-NSB-New Sotra Bridge", "QC-Tunnel works"}
        qc_roots = sorted(n for n in set(all_nodes) if n not in QC_EXCLUDE)
        print(f"\n── Folders QC encontrados en sidebar: {qc_roots} ──")

        if not qc_roots:
            print("  [!] No se encontraron folders QC en el sidebar. Verifica que el sidebar esté visible.")
            return

        for folder_name in qc_roots:
            root_cy = f"tree-view-node-{folder_name}"
            print(f"\n── Scrape recursivo: '{folder_name}' ──")
            found = await click_sidebar_item(page, folder_name)
            if not found:
                print(f"  [!] No encontré '{folder_name}' en el sidebar, saltando.")
                continue
            await scrape_tree_recursive(page, conn, root_cy, folder_name)

    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_all(db_path: Path = DB_PATH):
    """
    Ejecución completa — corre toda la noche:
    1. Tasks: F-Issues, Q-TAs, WIRs (vía saved filters)
    2. QICs: todas las carpetas QC con scrape recursivo por árbol del sidebar
    3. MIRs: carpetas MIR dentro del árbol (detectadas automáticamente)

    Carpetas QC raíz conocidas (cada una se recorre recursivamente):
    QC-Structures, QC-Blasting & Earthworks - ROA/STR, QC-Dry Stone Wall,
    QC-MEP, QC-NSB-New Sotra Bridge, QC-QHSE, QC-Roads, QC-Rock Support,
    QC-Tunnel works, QC-Utilities, MIR - SLCJV
    """
    # Carpetas raíz del sidebar — cada una se recorre con scrape_tree_recursive
    QC_ROOT_FOLDERS = [
        "QC-Structures",
        "QC-Blasting & Earthworks - ROA",
        "QC-Blasting & Earthworks - STR",
        "QC-Dry Stone Wall",
        "QC-MEP",
        "QC-NSB-New Sotra Bridge",
        "QC-QHSE, Sotra Link CJV",
        "QC-Roads",
        "QC-Rock Support",
        "QC-Tunnel works",
        "QC-Utilities",
        "MIR - SLCJV",
    ]

    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        # 1. Tasks: F-Issues, Q-TAs, WIRs por saved filters
        print("\n" + "="*60)
        print("  PASO 1/2 — Tasks (F-Issues, Q-TAs, WIRs)")
        print("="*60)
        await scrape_tasks_by_filters(page, conn)

        # 2. QICs y MIRs: navegación recursiva por árbol del sidebar
        print("\n" + "="*60)
        print("  PASO 2/2 — QICs y MIRs (todas las carpetas)")
        print("="*60)
        for root_name in QC_ROOT_FOLDERS:
            print(f"\n{'─'*50}")
            print(f"  → {root_name}")
            print(f"{'─'*50}")
            found = await click_sidebar_item(page, root_name)
            if not found:
                print(f"  [!] No encontré '{root_name}' en el sidebar — saltando")
                continue
            await scrape_tree_recursive(
                page, conn,
                node_cy=f"tree-view-node-{root_name}",
                node_name=root_name,
            )

        print("\n" + "="*60)
        print("  ✓ Scrape completo finalizado")
        print("="*60)

    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_count_forms(db_path: Path = DB_PATH):
    """
    Expande recursivamente todos los nodos QC del sidebar y compara
    los contadores de los nodos hoja con la DB.
    """
    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        print("\n  Expandiendo árbol QC del sidebar...")

        async def expand_all_qc():
            """Expande todos los nodos con closed-rotation bajo nodos QC/MIR."""
            for _ in range(10):  # máximo 10 rondas para árboles profundos
                expandable = await page.evaluate("""() => {
                    return Array.from(document.querySelectorAll('[data-cy^="tree-view-node-"]'))
                        .filter(n => {
                            const icon = n.querySelector('dlx-icon');
                            return icon && icon.className.includes('closed-rotation');
                        })
                        .map(n => n.getAttribute('data-cy'));
                }""")
                if not expandable:
                    break
                for cy in expandable:
                    try:
                        btn = page.locator(f'[data-cy="{cy}"] .d-flex.align-self-center').first
                        if await btn.count() > 0:
                            await btn.click()
                            await page.wait_for_timeout(300)
                    except Exception:
                        pass

        await expand_all_qc()
        print("  ✓ Árbol expandido")

        # Leer todos los nodos hoja (dlx-icon sin clase rotation = hoja)
        leaves = await page.evaluate("""() => {
            return Array.from(document.querySelectorAll('[data-cy^="tree-view-node-"]'))
                .filter(n => {
                    const icon = n.querySelector('dlx-icon');
                    // Hoja: dlx-icon existe pero sin rotation, o tiene spacer 20px
                    if (!icon) return false;
                    const cls = icon.className || '';
                    return !cls.includes('rotation');
                })
                .map(n => {
                    const name = n.getAttribute('data-cy').replace('tree-view-node-', '');
                    const counterEl = n.querySelector('span.text-detail');
                    const counterText = counterEl ? counterEl.textContent.trim() : '';
                    // Formato "X/Y" — Y es el total
                    const m = counterText.match(/(\\d+)\\/(\\d+)/);
                    const total = m ? parseInt(m[2]) : null;
                    return { name, counter: counterText, total };
                });
        }""")

        # Filtrar solo nodos QC y MIR
        relevant = [l for l in leaves if any(
            l['name'].startswith(p) for p in ('QC', 'MIR', 'Quality', 'Avvik')
        )]

        print(f"\n{'Workflow (nodo hoja)':<60} {'Dalux':>6}  {'DB':>6}  {'Diff':>6}")
        print("─" * 85)
        total_dalux = 0
        total_db = 0

        for item in relevant:
            dalux_n = item['total']
            name = item['name']
            db_n = conn.execute(
                "SELECT COUNT(*) FROM checklists WHERE workflow=? OR folder=?",
                (name, name)
            ).fetchone()[0]
            diff = (db_n - dalux_n) if dalux_n is not None else None
            dalux_str = str(dalux_n) if dalux_n is not None else "?"
            diff_str  = f"{diff:+d}" if diff is not None else "?"
            flag = " ⚠" if (diff is not None and diff < 0) else ""
            print(f"  {name:<58} {dalux_str:>6}  {db_n:>6}  {diff_str:>6}{flag}")
            if dalux_n:
                total_dalux += dalux_n
            total_db += db_n

        print("─" * 85)
        print(f"  {'TOTAL':<58} {total_dalux:>6}  {total_db:>6}  {total_db-total_dalux:>+6}")
        missing = total_dalux - total_db
        if missing > 0:
            print(f"\n  ⚠ Faltan {missing} registros en la DB vs Dalux")
        else:
            print(f"\n  ✓ DB completa (o con {abs(missing)} registros extra por duplicados)")

    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_test_excel(db_path: Path = DB_PATH):
    """
    Prueba del export Excel: navega manualmente al checklist, exporta UN solo Excel,
    muestra los datos que se importarían sin tocar la DB.
    """
    export_dir = Path("excel_exports")
    export_dir.mkdir(exist_ok=True)

    pw, ctx, page = await create_browser()
    try:
        input("\n  Navega manualmente al checklist que quieres probar y presiona ENTER: ")
        print(f"  URL: {page.url}")

        # Leer el título de la página desde dlx-animated-title (componente Angular del heading)
        h1_text = await page.evaluate("""() => {
            const el = document.querySelector('dlx-animated-title div');
            return el ? el.textContent.trim() : '';
        }""")
        if h1_text:
            form_name = h1_text
        else:
            title = await page.title() or "test_export"
            form_name = re.sub(r'\s*-\s*Dalux\s*$', '', title).strip() or "test_export"
        await ensure_all_columns(page)
        xlsx = await export_checklist_excel(page, export_dir, name=form_name)
        if not xlsx:
            print("  [!] No se pudo exportar el Excel")
            return

        import openpyxl
        wb = openpyxl.load_workbook(xlsx, data_only=True)
        ws = wb.active

        # Detectar fila de headers
        header_row = None
        for r in range(1, 15):
            if "No." in [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]:
                header_row = r
                break

        if not header_row:
            print("  [!] No se encontró fila de headers")
            return

        headers = [ws.cell(header_row, c).value for c in range(1, ws.max_column + 1)]
        data_rows = ws.max_row - header_row
        print(f"\n  ── Excel: {xlsx.name} ──")
        print(f"  Columnas: {len([h for h in headers if h])}")
        print(f"  Registros: {data_rows}")
        print(f"\n  Headers: {[h for h in headers if h]}")

        # Mostrar primer registro
        print(f"\n  ── Primer registro ──")
        for c, h in enumerate(headers, 1):
            v = ws.cell(header_row + 1, c).value
            if v:
                canon = EXCEL_CANON.get(h, "→ values_json")
                print(f"  {h!r:55} = {str(v)!r:30}  [{canon}]")

    finally:
        await ctx.close()
        await pw.stop()


# ── Export Excel ───────────────────────────────────────────────────────────────

# Mapeo de nombres de columna Excel → campos canónicos de la DB
EXCEL_CANON = {
    "No.":                                  "number",
    "Workflow":                             "workflow",
    "Status":                               "status",
    "Area":                                 "area_usuario",
    "SotraLink Area (1-11)":               "sotralink_area",
    "Modified by":                          "modified_by",
    "Date modified":                        "modified_date",
    "Created by":                           "created_by",
    "Date created":                         "created_date",
    "D1 - Completed records received":      "d1_status",
    "D1 - Completed records received (Comment)": "d1_comment",
    "Chainage":                             "chainage",
    "OBS":                                  "obs",
    "Works performed by":                   "works_performed_by",
    # Variantes del campo referencia
    "Drawing":                              "reference",
    "Structure number/Road number":         "reference",
    "Road number/Structure number":         "reference",
    "Road number":                          "reference",
    "Structure number":                     "reference",
}

# Columnas que NO van a values_json (ya tienen campo propio en DB)
EXCEL_SKIP_JSON = set(EXCEL_CANON.keys()) | {
    "Inspection plan", "Inspection point number", "Inspection point subject",
    "Linked to GIS", "TAG", "OBS METADATA", "Area2",
}


def import_excel_to_db(conn: sqlite3.Connection, xlsx_path: Path, folder: str = "") -> int:
    """
    Lee un Excel exportado de Dalux e inserta/actualiza registros en la DB.
    Fila 6 = headers, fila 7+ = datos (las primeras 5 filas son metadata).
    Retorna el número de registros procesados.
    """
    try:
        import openpyxl
    except ImportError:
        print("  [!] Instala openpyxl: pip install openpyxl")
        return 0

    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ws = wb.active

    # Detectar fila de headers (primera fila con "No." en alguna columna)
    header_row = None
    for r in range(1, min(15, ws.max_row + 1)):
        vals = [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
        if "No." in vals:
            header_row = r
            break
    if not header_row:
        print(f"  [!] No se encontró fila de headers en {xlsx_path.name}")
        return 0

    headers = [ws.cell(header_row, c).value for c in range(1, ws.max_column + 1)]
    count = 0

    for r in range(header_row + 1, ws.max_row + 1):
        row = {}
        for c, h in enumerate(headers, 1):
            v = ws.cell(r, c).value
            if v is None:
                continue
            # Convertir fechas a string ISO
            if hasattr(v, "isoformat"):
                v = f"{v.strftime('%b')} {v.day} {v.year}, {v.strftime('%I').lstrip('0') or '12'}:{v.strftime('%M')} {v.strftime('%p')}"
            row[h] = str(v).strip() if v else ""

        number = row.get("No.", "")
        if not number:
            continue

        # Canonical fields — Area2 stored separately, not merged into area_usuario
        canonical = {}
        for excel_col, db_col in EXCEL_CANON.items():
            val = row.get(excel_col, "")
            if val and db_col not in canonical:
                canonical[db_col] = val
        area2_val = row.get("Area2", "").strip()
        if area2_val:
            canonical["area2"] = area2_val

        # values_json con todo lo que no es canónico
        values_json = json.dumps(
            {k: v for k, v in row.items() if k not in EXCEL_SKIP_JSON and v},
            ensure_ascii=False
        )

        record_type = detect_record_type(number)
        now = datetime.now().isoformat()

        conn.execute("""
            INSERT INTO checklists
                (number, type, workflow, folder, status, area_usuario, sotralink_area, area2,
                 modified_by, modified_date, created_by, created_date,
                 d1_status, d1_comment, chainage, obs, reference,
                 works_performed_by, values_json, scraped_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(number) DO UPDATE SET
                workflow       = COALESCE(NULLIF(excluded.workflow,''),       workflow),
                status         = COALESCE(NULLIF(excluded.status,''),         status),
                area_usuario   = COALESCE(NULLIF(excluded.area_usuario,''),   area_usuario),
                sotralink_area = COALESCE(NULLIF(excluded.sotralink_area,''), sotralink_area),
                area2          = COALESCE(NULLIF(excluded.area2,''),          area2),
                modified_by    = COALESCE(NULLIF(excluded.modified_by,''),    modified_by),
                modified_date  = COALESCE(NULLIF(excluded.modified_date,''),  modified_date),
                created_by     = COALESCE(NULLIF(excluded.created_by,''),     created_by),
                created_date   = COALESCE(NULLIF(excluded.created_date,''),   created_date),
                d1_status      = COALESCE(NULLIF(excluded.d1_status,''),      d1_status),
                d1_comment     = COALESCE(NULLIF(excluded.d1_comment,''),     d1_comment),
                chainage       = COALESCE(NULLIF(excluded.chainage,''),       chainage),
                obs            = COALESCE(NULLIF(excluded.obs,''),            obs),
                reference      = COALESCE(NULLIF(excluded.reference,''),      reference),
                works_performed_by = COALESCE(NULLIF(excluded.works_performed_by,''), works_performed_by),
                values_json    = COALESCE(NULLIF(excluded.values_json,'{}'),  values_json),
                scraped_at     = excluded.scraped_at
        """, (
            number, record_type,
            canonical.get("workflow", ""),
            folder or canonical.get("workflow", ""),
            canonical.get("status", ""),
            canonical.get("area_usuario", ""),
            canonical.get("sotralink_area", ""),
            canonical.get("area2", ""),
            canonical.get("modified_by", ""),
            canonical.get("modified_date", ""),
            canonical.get("created_by", ""),
            canonical.get("created_date", ""),
            canonical.get("d1_status", ""),
            canonical.get("d1_comment", ""),
            canonical.get("chainage", ""),
            canonical.get("obs", ""),
            canonical.get("reference", ""),
            canonical.get("works_performed_by", ""),
            values_json, now,
        ))
        count += 1

    conn.commit()
    return count


async def export_checklist_excel(page: Page, download_dir: Path, name: str = "") -> Path | None:
    """
    Exporta la lista actual como Excel usando el menú More → Export.
    Retorna la ruta al archivo descargado, o None si falla.
    """
    try:
        # More button
        more_btn = page.locator('button.btn-tertiary:has-text("More")')
        if await more_btn.count() == 0:
            print("  [warn] No se encontró botón 'More'")
            return None
        await more_btn.click()
        await page.wait_for_timeout(500)

        # Export menu item — confirmado: data-cy="field-checklist-export"
        export_item = page.locator('[data-cy="field-checklist-export"]')
        if await export_item.count() == 0:
            await page.keyboard.press("Escape")
            print("  [warn] No se encontró opción 'Export' en el menú")
            return None
        await export_item.click()
        await page.wait_for_timeout(800)

        # Seleccionar "Entire list" — por defecto viene "Selected checklists"
        entire = page.locator('[data-cy="radioButton-Entire list"]')
        if await entire.count() > 0:
            await entire.click()
            await page.wait_for_timeout(300)

        # Asegurar "Table (Excel)" marcado — es el primer checkbox del modal
        chk = page.locator('input[data-cy="checkbox-input-field"]').first
        if await chk.count() > 0 and not await chk.is_checked():
            await chk.check()

        # Click Export (botón de confirmación dentro del modal, sin data-cy)
        await page.locator('button.btn-primary:has-text("Export")').click()

        # Esperar "Preparing file..." luego "The file is ready"
        await page.wait_for_selector('text=Preparing file', timeout=10000)
        await page.wait_for_selector('text=The file is ready', timeout=120000)

        # Click Open — data-cy confirmado: "print_job_download-open-btn"
        async with page.expect_download() as dl_info:
            await page.locator('[data-cy="print_job_download-open-btn"]').click()
        download = await dl_info.value

        # Usar nombre del formulario si está disponible, limpiar caracteres inválidos
        from datetime import datetime as _dt
        ts = _dt.now().strftime("%Y-%m-%d_%I%M%p")  # ej. 2026-06-08_1050AM
        if name:
            safe_name = re.sub(r'[\\/*?:"<>|]', "_", name)[:100]
            dest = download_dir / f"{safe_name}_{ts}.xlsx"
        else:
            stem = Path(download.suggested_filename).stem
            dest = download_dir / f"{stem}_{ts}.xlsx"
        await download.save_as(dest)
        print(f"  ✓ Excel descargado: {dest.name}")
        return dest

    except Exception as e:
        print(f"  [warn] export_checklist_excel: {e}")
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        return None


async def excel_export_recursive(page: Page, conn: sqlite3.Connection,
                                  node_cy: str, node_name: str,
                                  export_dir: Path, root_folder: str = "",
                                  depth: int = 0) -> int:
    """
    Recorre el árbol del sidebar igual que scrape_tree_recursive pero exporta Excel
    en lugar de scrape de tabla virtual. Devuelve total de registros importados.
    """
    indent = "  " * depth
    children = await get_tree_children(page, node_cy)
    total = 0

    if not children:
        # Nodo hoja sin hijos detectados
        print(f"{indent}[hoja] {node_name}")
        await page.wait_for_timeout(500)
        has_table = await wait_for_table(page, timeout=8000)
        if not has_table:
            print(f"{indent}  [skip] sin tabla")
            return 0
        folder_label = root_folder or node_name
        await ensure_all_columns(page)
        xlsx = await export_checklist_excel(page, export_dir, name=node_name)
        if xlsx:
            n = import_excel_to_db(conn, xlsx, folder=folder_label)
            conn.commit()
            total += n
            print(f"{indent}  ✓ {n} registros")
        return total

    for child in children:
        child_name = child["name"]
        child_cy   = child["data_cy"]
        node_type  = child["node_type"]
        counts     = child.get("counts", "")
        icon       = "📋" if node_type == "checklist" else ("📄" if node_type == "mir" else "📁")
        print(f"{indent}{icon} {child_name}  {counts}")

        if node_type in ("checklist", "mir"):
            found = await click_by_cy(page, child_cy) or await click_sidebar_item(page, child_name)
            if not found:
                print(f"{indent}  [!] No encontré '{child_name}' — saltando")
                continue
            await page.wait_for_timeout(1000)
            has_table = await wait_for_table(page, timeout=8000)
            if not has_table:
                print(f"{indent}  [skip] sin tabla o vacía")
                continue
            folder_label = root_folder or node_name
            await ensure_all_columns(page)
            xlsx = await export_checklist_excel(page, export_dir, name=child_name)
            if xlsx:
                n = import_excel_to_db(conn, xlsx, folder=folder_label)
                conn.commit()
                total += n
                print(f"{indent}  ✓ {n} registros importados")

        else:
            # Folder — expandir y recursar
            found = await click_by_cy(page, child_cy) or await click_sidebar_item(page, child_name)
            if not found:
                continue
            await page.wait_for_timeout(500)
            sub = await excel_export_recursive(
                page, conn, child_cy, child_name,
                export_dir, root_folder=root_folder or node_name,
                depth=depth + 1
            )
            total += sub

    return total


async def run_excel_export(db_path: Path = DB_PATH):
    """
    Exporta todos los checklists QC como Excel y los importa a la DB.
    Usa los mismos folders raíz QC que qc_full (detectados dinámicamente por nombre).
    Los archivos Excel se guardan en ./excel_exports/.
    """
    export_dir = Path("excel_exports")
    export_dir.mkdir(exist_ok=True)

    conn = init_db(db_path)
    pw, ctx, page = await create_browser()
    try:
        print(f"\n  Los Excel se guardarán en: {export_dir.resolve()}")

        # Misma detección de roots QC que run_qc_full
        all_nodes = await page.evaluate("""() => {
            const nodes = document.querySelectorAll('[data-cy^="tree-view-node-QC"]');
            return Array.from(nodes).map(n => n.getAttribute('data-cy').replace('tree-view-node-', ''));
        }""")
        QC_EXCLUDE = {"QC-NSB-New Sotra Bridge", "QC-Tunnel works"}
        qc_roots = sorted(n for n in set(all_nodes) if n not in QC_EXCLUDE)
        print(f"\n── Folders QC encontrados: {qc_roots} ──")

        if not qc_roots:
            print("  [!] No se encontraron folders QC en el sidebar.")
            return

        total_imported = 0
        for folder_name in qc_roots:
            root_cy = f"tree-view-node-{folder_name}"
            print(f"\n── Excel export: '{folder_name}' ──")
            found = await click_sidebar_item(page, folder_name)
            if not found:
                print(f"  [!] No encontré '{folder_name}' — saltando")
                continue
            await page.wait_for_timeout(500)
            n = await excel_export_recursive(
                page, conn, root_cy, folder_name,
                export_dir, root_folder=folder_name
            )
            total_imported += n
            print(f"  └─ {folder_name}: {n} registros importados")

        print(f"\n  ── Total importado: {total_imported} registros ──")

    finally:
        await ctx.close()
        await pw.stop()
        conn.close()


async def run_import_excel(db_path: Path = DB_PATH):
    """
    Importa todos los archivos .xlsx de la carpeta excel_exports/ a la DB.
    Útil si ya tienes los Excel descargados manualmente.
    """
    export_dir = Path("excel_exports")
    if not export_dir.exists():
        print("  [!] No existe la carpeta excel_exports/")
        return

    conn = init_db(db_path)
    files = [f for f in export_dir.glob("*.xlsx") if not f.name.startswith("~$")]
    print(f"  {len(files)} archivos Excel encontrados en {export_dir}")

    total = 0
    for f in sorted(files):
        n = import_excel_to_db(conn, f)
        print(f"  {f.name}: {n} registros")
        total += n

    print(f"\n  ── Total importado: {total} registros ──")
    conn.close()


# ── Entrypoint CLI ─────────────────────────────────────────────────────────────

COMMANDS = {
    "tasks":          run_tasks,        # F-Issues + Q-TAs + WIRs via saved filters (auto)
    "all_tasks":      run_all_tasks,    # All Tasks completo (13000+)
    "test_tasks":     run_test_tasks,
    "test_columns":   run_test_columns,  # Prueba column picker en UN checklist (navegar manualmente)
    "qc_only":        run_qc_recursive, # Solo QICs — navega árbol desde QC-Structures
    "qc_full":        run_qc_full,      # Todos los folders QC raíz (detectados dinámicamente por nombre)
    "qc_recursive":   run_qc_recursive, # alias de qc_only
    "qc":             run_qc_structures,
    "qc_all":         run_all_qc,
    "mir":            run_mir_slcjv,
    "count_forms":    run_count_forms,   # Compara contadores del sidebar con la DB
    "test_excel":     run_test_excel,    # Prueba export Excel en UN checklist (navegar manualmente)
    "excel_export":   run_excel_export,  # Exporta todos los QC como Excel e importa a DB
    "import_excel":   run_import_excel,  # Importa Excel de excel_exports/ a DB (sin browser)
    "discover":       run_discover,
    "discover_tasks": run_discover_tasks,
    "details":        run_details_active,
    "qc_details":     run_qc_details,
    "all":            run_all,
}

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"

    # Comando debug: muestra botones de paginación en pantalla
    if cmd == "debug":
        async def run_debug():
            pw, ctx, page = await create_browser()
            try:
                print("\n── DEBUG: botones de paginación ──")
                print("Navega a cualquier lista de Dalux con registros y presiona ENTER")
                input("> ENTER: ")
                await page.wait_for_timeout(1000)

                print("\nTodos los botones en pantalla:")
                buttons = await page.query_selector_all("button")
                for b in buttons:
                    aria = (await b.get_attribute("aria-label") or "").strip()
                    txt  = (await b.inner_text()).strip()[:40]
                    dis  = await b.get_attribute("disabled")
                    cls  = (await b.get_attribute("class") or "")[:60]
                    print(f"  aria='{aria}'  txt='{txt}'  disabled={dis is not None}  class='{cls}'")

                print("\nTexto de paginación:")
                body = await page.inner_text("body")
                for line in body.split("\n"):
                    if re.search(r"showing|page|pag", line, re.IGNORECASE) and re.search(r"\d", line):
                        print(f"  {line.strip()[:100]}")
            finally:
                await ctx.close()
                await pw.stop()

        asyncio.run(run_debug())
        sys.exit(0)

    # Comando especial: test "nombre de carpeta"
    if cmd == "test":
        folder = sys.argv[2] if len(sys.argv) > 2 else "128-QIC Structural Concrete Works"
        limit  = int(sys.argv[3]) if len(sys.argv) > 3 else 5
        print(f"\n{'='*60}")
        print(f"  Dalux Scraper — TEST: {folder}")
        print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"{'='*60}\n")
        asyncio.run(run_test_folder(folder, detail_limit=limit))
        print("\n✓ Completado")
        sys.exit(0)

    # Comando import_excel: sin argumentos = importa todo excel_exports/
    if cmd == "import_excel":
        if len(sys.argv) >= 3:
            # Archivo específico pasado como argumento
            filepath = sys.argv[2]
            rec_type = sys.argv[3] if len(sys.argv) > 3 else "auto"
            import_excel(filepath, rec_type)
            sys.exit(0)
        # Sin argumentos → cae al flujo normal (run_import_excel en COMMANDS)

    if cmd not in COMMANDS and cmd not in ("test", "debug", "import_excel"):
        print(f"Uso: python dalux_sync.py [comando]")
        print("\nComandos:")
        print("  tasks              — scraping de tasks por saved filters (F-Issues, Q-TAs, WIRs)")
        print("  qc_recursive       — navega árbol recursivo (QC-Structures por defecto)")
        print('  qc_recursive "Nombre"  — mismo, empezando desde un nodo específico')
        print("  qc_all             — scraping de todas las carpetas QC (método antiguo)")
        print("  mir                — scraping de lista MIR-SLCJV")
        print("  discover           — descubrir IDs de carpetas QC")
        print("  details            — abrir detalles de registros activos")
        print("  qc_details         — extraer contenido completo de todos los formularios QC")
        print("  all                — ejecución completa (discover + tasks + qc_all + mir)")
        print("  import_excel <archivo.xlsx> [tipo]  — importar Excel exportado de Dalux")
        print('  test "nombre"      — probar extracción en una subcarpeta específica')
        print("  debug              — inspeccionar botones de paginación")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  Dalux Scraper — {cmd.upper()}")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}\n")

    # qc_recursive acepta nodo raíz opcional como segundo argumento
    if cmd == "qc_recursive":
        root = sys.argv[2] if len(sys.argv) > 2 else "QC-Structures"
        asyncio.run(run_qc_recursive(root_node=root))
    else:
        asyncio.run(COMMANDS[cmd]())
    print("\n✓ Completado")
