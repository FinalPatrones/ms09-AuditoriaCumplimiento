"""PDF de texto mínimo (PDF 1.4, Helvetica, WinAnsi) para descargar los reportes.

Los reportes de auditoría son texto en columnas: no justifican una dependencia nueva
(con hashes en el lock) ni un motor de maquetación. Este escritor arma páginas A4 con
líneas de texto, títulos en negrita y numeración. Los caracteres fuera de Latin-1 salen
como ``?``; el español (tildes, ñ, ¿, ¡) entra completo.
"""

from dataclasses import dataclass

ANCHO, ALTO = 595, 842  # A4 en puntos
MARGEN = 50
INTERLINEA = 14
CUERPO, TITULO = 9, 13
LINEAS_POR_PAGINA = (ALTO - 2 * MARGEN - 2 * INTERLINEA) // INTERLINEA
CARACTERES_POR_LINEA = 105
SANGRIA = '    '


@dataclass(frozen=True)
class Linea:
    texto: str
    titulo: bool = False


def _escapar(texto: str) -> bytes:
    crudo = texto.encode('cp1252', errors='replace')
    return crudo.replace(b'\\', b'\\\\').replace(b'(', b'\\(').replace(b')', b'\\)')


def _partir(linea: Linea) -> list[Linea]:
    """Corta las líneas largas (el cuerpo va en Helvetica 9 con ~105 caracteres por línea)."""
    texto = linea.texto
    if linea.titulo or len(texto) <= CARACTERES_POR_LINEA:
        return [linea]
    partes = []
    while len(texto) > CARACTERES_POR_LINEA:
        # El espacio debe estar después de la sangría; si no, se corta la palabra (si no, no avanza).
        corte = texto.rfind(' ', len(SANGRIA) + 1, CARACTERES_POR_LINEA)
        corte = CARACTERES_POR_LINEA if corte == -1 else corte
        partes.append(Linea(texto[:corte]))
        texto = SANGRIA + texto[corte:].lstrip()
    partes.append(Linea(texto))
    return partes


def _contenido(lineas: list[Linea], pagina: int, paginas: int, pie: str) -> bytes:
    trozos = [b'BT']
    y = ALTO - MARGEN
    for linea in lineas:
        fuente, tamano = (b'/F2', TITULO) if linea.titulo else (b'/F1', CUERPO)
        trozos.append(b'%s %d Tf 1 0 0 1 %d %d Tm (%s) Tj' % (fuente, tamano, MARGEN, y, _escapar(linea.texto)))
        y -= INTERLINEA
    pie_texto = f'{pie} · Página {pagina} de {paginas}'
    trozos.append(b'/F1 8 Tf 1 0 0 1 %d %d Tm (%s) Tj' % (MARGEN, MARGEN - 20, _escapar(pie_texto)))
    trozos.append(b'ET')
    return b'\n'.join(trozos)


def documento(lineas: list[Linea], titulo: str, pie: str) -> bytes:
    """Bytes del PDF con las líneas repartidas en páginas."""
    planas = [parte for linea in lineas for parte in _partir(linea)] or [Linea('')]
    paginas = [planas[i:i + LINEAS_POR_PAGINA] for i in range(0, len(planas), LINEAS_POR_PAGINA)]
    total = len(paginas)
    # Objetos: 1 catálogo, 2 páginas, 3 Helvetica, 4 Helvetica-Bold, 5 info; luego página y contenido.
    objetos: list[bytes] = [b'', b'',
                            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
                            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>',
                            b'<< /Title (%s) /Producer (ms09 Acciones UD) >>' % _escapar(titulo)]
    hijos = []
    for numero, lineas_pagina in enumerate(paginas, start=1):
        flujo = _contenido(lineas_pagina, numero, total, pie)
        id_pagina, id_flujo = len(objetos) + 1, len(objetos) + 2
        hijos.append(b'%d 0 R' % id_pagina)
        objetos.append(b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources << /Font << /F1 3 0 R '
                       b'/F2 4 0 R >> >> /Contents %d 0 R >>' % (ANCHO, ALTO, id_flujo))
        objetos.append(b'<< /Length %d >>\nstream\n%s\nendstream' % (len(flujo), flujo))
    objetos[0] = b'<< /Type /Catalog /Pages 2 0 R >>'
    objetos[1] = b'<< /Type /Pages /Kids [%s] /Count %d >>' % (b' '.join(hijos), total)
    return _serializar(objetos)


def _serializar(objetos: list[bytes]) -> bytes:
    """Cabecera, objetos numerados desde 1, tabla xref y trailer."""
    salida = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    posiciones = []
    for indice, cuerpo in enumerate(objetos, start=1):
        posiciones.append(len(salida))
        salida += b'%d 0 obj\n%s\nendobj\n' % (indice, cuerpo)
    inicio_xref = len(salida)
    salida += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objetos) + 1)
    salida += b''.join(b'%010d 00000 n \n' % p for p in posiciones)
    salida += b'trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (
        len(objetos) + 1, inicio_xref)
    return bytes(salida)
