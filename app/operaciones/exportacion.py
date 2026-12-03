"""Generación de archivos PDF y Excel para los reportes (SCRUM-57).

Los reportes se describen con `Seccion` y `Columna`, independientes del
formato, y se convierten en una descarga con `respuesta_excel` (un `.xlsx`
generado con openpyxl) o con `respuesta_pdf` (un `.pdf` generado con
reportlab). Así el historial del cliente y el reporte de transacciones y
ganancias comparten el mismo código de exportación.

En el Excel los montos se guardan como números (no como texto) para que se
puedan sumar y ordenar; en el PDF se muestran con el formato paraguayo
(punto de miles y coma decimal).
"""

from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .templatetags.formato_numeros import formatear_numero_py

TIPO_EXCEL = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
TIPO_PDF = 'application/pdf'

FORMATO_FECHA = '%d/%m/%Y %H:%M'

# Colores compartidos por el Excel y el PDF
_COLOR_ENCABEZADO = '1E3A5F'
_COLOR_FILA_ALTERNA = 'F3F6FA'


@dataclass
class Columna:
    """Columna de un reporte.

    Attributes:
        titulo: Encabezado de la columna.
        tipo: `texto`, `numero` o `fecha`. Los números se alinean a la
            derecha y en Excel quedan como valores numéricos.
        decimales: Decimales con que se muestran los números.
        ancho: Peso relativo del ancho de la columna en el PDF.
    """
    titulo: str
    tipo: str = 'texto'
    decimales: int = 2
    ancho: float = 1


@dataclass
class Seccion:
    """Tabla de un reporte: una hoja en el Excel y un bloque en el PDF.

    Attributes:
        titulo: Título de la tabla (y nombre de la hoja de Excel).
        columnas: Lista de `Columna`.
        filas: Lista de filas; cada fila es una lista de valores en el orden
            de `columnas` (`None` se muestra vacío).
        pie: Fila opcional de totales, que se muestra en negrita al final.
        mensaje_vacio: Texto que se muestra cuando no hay filas.
    """
    titulo: str
    columnas: list
    filas: list
    pie: list = None
    mensaje_vacio: str = 'No hay registros que coincidan con los filtros seleccionados.'


@dataclass
class Reporte:
    """Datos comunes de un reporte descargable.

    Attributes:
        titulo: Título principal del reporte.
        secciones: Lista de `Seccion`.
        filtros: Lista de pares `(etiqueta, valor)` con los filtros aplicados.
        generado: Fecha y hora de generación (por defecto, ahora).
    """
    titulo: str
    secciones: list
    filtros: list = field(default_factory=list)
    generado: datetime = None

    def __post_init__(self):
        """Completa la fecha de generación con la hora local actual."""
        if self.generado is None:
            self.generado = timezone.localtime()

    def texto_filtros(self):
        """Devuelve los filtros aplicados como una sola línea de texto.

        Returns:
            str: `Etiqueta: valor · Etiqueta: valor`, o `Sin filtros`.
        """
        if not self.filtros:
            return 'Sin filtros'
        return ' · '.join(f'{etiqueta}: {valor}' for etiqueta, valor in self.filtros)


def _fecha_sin_zona(valor):
    """Convierte un datetime a la hora local sin zona horaria (Excel no admite zonas).

    Args:
        valor: `datetime` consciente o ingenuo.

    Returns:
        datetime: Hora local sin `tzinfo`.
    """
    if timezone.is_aware(valor):
        valor = timezone.localtime(valor)
    return valor.replace(tzinfo=None)


def _texto(valor, columna):
    """Formatea un valor para mostrarlo en el PDF.

    Args:
        valor: Valor de la celda.
        columna: `Columna` a la que pertenece.

    Returns:
        str: Texto de la celda.
    """
    if valor is None:
        return ''
    if columna.tipo == 'numero' and not isinstance(valor, str):
        return formatear_numero_py(valor, decimales=columna.decimales)
    if columna.tipo == 'fecha' and isinstance(valor, datetime):
        return _fecha_sin_zona(valor).strftime(FORMATO_FECHA)
    return str(valor)


def _descarga(contenido, nombre_archivo, tipo):
    """Arma la respuesta HTTP que descarga un archivo.

    Args:
        contenido: Bytes del archivo.
        nombre_archivo: Nombre con extensión.
        tipo: Content-Type del archivo.

    Returns:
        HttpResponse: Respuesta con `Content-Disposition: attachment`.
    """
    respuesta = HttpResponse(contenido, content_type=tipo)
    respuesta['Content-Disposition'] = f'attachment; filename="{nombre_archivo}"'
    return respuesta


# --- Excel ----------------------------------------------------------------

def _nombre_hoja(titulo, usados):
    """Devuelve un nombre de hoja válido para Excel (máx. 31 caracteres, sin repetir).

    Args:
        titulo: Título deseado.
        usados: Conjunto de nombres ya usados en el libro.

    Returns:
        str: Nombre de hoja.
    """
    limpio = ''.join('-' if c in '[]:*?/\\' else c for c in titulo)[:31] or 'Hoja'
    nombre, n = limpio, 2
    while nombre in usados:
        sufijo = f' ({n})'
        nombre, n = limpio[:31 - len(sufijo)] + sufijo, n + 1
    usados.add(nombre)
    return nombre


def _escribir_hoja(hoja, reporte, seccion):
    """Escribe una sección en una hoja: título, filtros, encabezados, filas y pie.

    Args:
        hoja: Hoja de openpyxl.
        reporte: `Reporte` al que pertenece la sección.
        seccion: `Seccion` a escribir.
    """
    hoja.append([reporte.titulo])
    hoja['A1'].font = Font(bold=True, size=13)
    hoja.append([f'Generado: {reporte.generado:%d/%m/%Y %H:%M}'])
    hoja.append([f'Filtros: {reporte.texto_filtros()}'])
    hoja.append([seccion.titulo])
    hoja.cell(row=4, column=1).font = Font(bold=True)

    hoja.append([columna.titulo for columna in seccion.columnas])
    fila_encabezado = hoja.max_row
    for celda in hoja[fila_encabezado]:
        celda.font = Font(bold=True, color='FFFFFF')
        celda.fill = PatternFill('solid', fgColor=_COLOR_ENCABEZADO)
        celda.alignment = Alignment(vertical='center')

    filas = list(seccion.filas)
    if not filas:
        hoja.append([seccion.mensaje_vacio])
    for valores in filas + ([seccion.pie] if seccion.pie else []):
        hoja.append([
            _fecha_sin_zona(valor) if isinstance(valor, datetime) else valor
            for valor in valores
        ])
        for celda, columna in zip(hoja[hoja.max_row], seccion.columnas):
            if columna.tipo == 'numero' and not isinstance(celda.value, str):
                celda.number_format = '#,##0' if columna.decimales == 0 else '#,##0.' + '0' * columna.decimales
                celda.alignment = Alignment(horizontal='right')
            elif columna.tipo == 'fecha':
                celda.number_format = 'dd/mm/yyyy hh:mm'
    if seccion.pie:
        for celda in hoja[hoja.max_row]:
            celda.font = Font(bold=True)

    hoja.freeze_panes = hoja.cell(row=fila_encabezado + 1, column=1)
    for indice, columna in enumerate(seccion.columnas, start=1):
        largo = max(
            [len(columna.titulo)]
            + [len(_texto(valores[indice - 1], columna)) for valores in filas if len(valores) >= indice]
        )
        hoja.column_dimensions[get_column_letter(indice)].width = min(max(largo + 2, 10), 45)


def respuesta_excel(reporte, nombre_archivo):
    """Genera el reporte como un archivo `.xlsx` descargable (una hoja por sección).

    Args:
        reporte: `Reporte` a exportar.
        nombre_archivo: Nombre del archivo, con extensión `.xlsx`.

    Returns:
        HttpResponse: Descarga del archivo Excel.
    """
    libro = Workbook()
    libro.remove(libro.active)
    usados = set()
    for seccion in reporte.secciones:
        _escribir_hoja(libro.create_sheet(_nombre_hoja(seccion.titulo, usados)), reporte, seccion)

    buffer = BytesIO()
    libro.save(buffer)
    return _descarga(buffer.getvalue(), nombre_archivo, TIPO_EXCEL)


# --- PDF ------------------------------------------------------------------

def _tabla_pdf(seccion, ancho_disponible, estilo_celda, estilo_numero):
    """Convierte una sección en una tabla de reportlab.

    Args:
        seccion: `Seccion` a dibujar.
        ancho_disponible: Ancho útil de la página, en puntos.
        estilo_celda: `ParagraphStyle` para textos.
        estilo_numero: `ParagraphStyle` para números (alineado a la derecha).

    Returns:
        Table | Paragraph: La tabla, o el mensaje de "sin registros".
    """
    filas = list(seccion.filas)
    if not filas:
        return Paragraph(seccion.mensaje_vacio, estilo_celda)

    def celda(valor, columna, negrita=False, encabezado=False):
        texto = _texto(valor, columna).replace('&', '&amp;').replace('<', '&lt;')
        if negrita:
            texto = f'<b>{texto}</b>'
        if encabezado:
            # TEXTCOLOR de la tabla no alcanza a los Paragraph: el color va en el texto
            texto = f'<font color="white">{texto}</font>'
        return Paragraph(texto, estilo_numero if columna.tipo == 'numero' else estilo_celda)

    datos = [[celda(c.titulo, c, negrita=True, encabezado=True) for c in seccion.columnas]]
    datos += [[celda(v, c) for v, c in zip(valores, seccion.columnas)] for valores in filas]
    if seccion.pie:
        datos.append([celda(v, c, negrita=True) for v, c in zip(seccion.pie, seccion.columnas)])

    pesos = [c.ancho for c in seccion.columnas]
    anchos = [ancho_disponible * p / sum(pesos) for p in pesos]
    tabla = Table(datos, colWidths=anchos, repeatRows=1)
    estilo = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#' + _COLOR_ENCABEZADO)),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#C9D2DE')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]
    for i in range(1, len(filas) + 1):
        if i % 2 == 0:
            estilo.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#' + _COLOR_FILA_ALTERNA)))
    if seccion.pie:
        estilo.append(('LINEABOVE', (0, -1), (-1, -1), 1, colors.HexColor('#' + _COLOR_ENCABEZADO)))
    tabla.setStyle(TableStyle(estilo))
    return tabla


def respuesta_pdf(reporte, nombre_archivo):
    """Genera el reporte como un archivo `.pdf` descargable (A4 apaisado).

    Args:
        reporte: `Reporte` a exportar.
        nombre_archivo: Nombre del archivo, con extensión `.pdf`.

    Returns:
        HttpResponse: Descarga del archivo PDF.
    """
    buffer = BytesIO()
    margen = 1.2 * cm
    documento = SimpleDocTemplate(
        buffer, pagesize=landscape(A4), title=reporte.titulo, author='Global Exchange',
        leftMargin=margen, rightMargin=margen, topMargin=margen, bottomMargin=margen,
    )
    estilos = getSampleStyleSheet()
    estilo_celda = ParagraphStyle('celda', parent=estilos['Normal'], fontSize=7.5, leading=9)
    estilo_numero = ParagraphStyle('numero', parent=estilo_celda, alignment=2)  # 2 = derecha
    estilo_meta = ParagraphStyle('meta', parent=estilos['Normal'], fontSize=8.5, textColor=colors.grey)

    contenido = [
        Paragraph(reporte.titulo, estilos['Title']),
        Paragraph(f'Generado: {reporte.generado:%d/%m/%Y %H:%M}', estilo_meta),
        Paragraph(f'Filtros: {reporte.texto_filtros()}', estilo_meta),
    ]
    for seccion in reporte.secciones:
        contenido += [
            Spacer(1, 0.4 * cm),
            Paragraph(seccion.titulo, estilos['Heading3']),
            _tabla_pdf(seccion, documento.width, estilo_celda, estilo_numero),
        ]

    def numerar_pagina(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 7.5)
        canvas.setFillColor(colors.grey)
        canvas.drawRightString(doc.pagesize[0] - margen, margen / 2, f'Página {doc.page}')
        canvas.drawString(margen, margen / 2, 'Global Exchange')
        canvas.restoreState()

    documento.build(contenido, onFirstPage=numerar_pagina, onLaterPages=numerar_pagina)
    return _descarga(buffer.getvalue(), nombre_archivo, TIPO_PDF)
