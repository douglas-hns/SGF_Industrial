from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile
import re


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
ET.register_namespace("", MAIN_NS)
ET.register_namespace("r", REL_NS)


def _tag(name):
    return f"{{{MAIN_NS}}}{name}"


def _coluna(indice):
    letras = ""
    while indice:
        indice, resto = divmod(indice - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def _nome_planilha(nome, usados):
    nome = re.sub(r"[\\/*?:\[\]]", " ", str(nome or "Dados")).strip()
    nome = nome[:31] or "Dados"
    base = nome
    contador = 2
    while nome.casefold() in usados:
        sufixo = f" {contador}"
        nome = base[:31 - len(sufixo)] + sufixo
        contador += 1
    usados.add(nome.casefold())
    return nome


def _decimal_br(valor):
    texto = str(valor).strip()
    if not texto or texto in ("—", "-"):
        return None
    texto = texto.replace("R$", "").replace("%", "").replace(" ", "")
    negativo = texto.startswith("(") and texto.endswith(")")
    if negativo:
        texto = texto[1:-1]
    texto = texto.replace(".", "").replace(",", ".")
    try:
        numero = Decimal(texto)
    except InvalidOperation:
        return None
    return -numero if negativo else numero


def _valor_celula(cabecalho, valor):
    texto = str(valor or "").strip()
    nome = str(cabecalho or "").casefold()

    if not texto or texto in ("—", "-"):
        return "texto", texto

    if any(palavra in nome for palavra in ("competência", "competencia")):
        try:
            mes, ano = texto.split("/")
            data = date(int(ano), int(mes), 1)
            return "mes", (data - date(1899, 12, 30)).days
        except (ValueError, TypeError):
            return "texto", texto

    if any(palavra in nome for palavra in (
        "data", "vencimento", "admissão", "admissao",
        "retirada", "devolução", "devolucao"
    )):
        try:
            data = datetime.strptime(texto, "%d/%m/%Y").date()
            return "data", (data - date(1899, 12, 30)).days
        except ValueError:
            return "texto", texto

    if "percentual" in nome:
        numero = _decimal_br(texto)
        if numero is not None:
            return "percentual", float(numero / Decimal(100))

    if any(palavra in nome for palavra in (
        "valor", "preço", "preco", "recebido", "pago", "resultado",
        "saldo", "comissão", "comissao", "remuneração", "remuneracao",
        "salário", "salario",
        "faturamento", "entrada",
        "saída", "saida", "vale-transporte", "vale-alimentação",
        "vale-alimentacao"
    )):
        numero = _decimal_br(texto)
        if numero is not None:
            return "moeda", float(numero)

    if any(palavra in nome for palavra in (
        "quantidade", "horas", "faltas", "atrasos", "unidades", "vendas"
    )):
        numero = _decimal_br(texto)
        if numero is not None:
            return "numero", float(numero)

    return "texto", texto


def _criar_estilos():
    estilos = ET.Element(_tag("styleSheet"))
    formatos = ET.SubElement(estilos, _tag("numFmts"), {"count": "4"})
    ET.SubElement(formatos, _tag("numFmt"), {
        "numFmtId": "164", "formatCode": '"R$" #,##0.00;[Red]-"R$" #,##0.00'
    })
    ET.SubElement(formatos, _tag("numFmt"), {
        "numFmtId": "165", "formatCode": "dd/mm/yyyy"
    })
    ET.SubElement(formatos, _tag("numFmt"), {
        "numFmtId": "166", "formatCode": "mm/yyyy"
    })
    ET.SubElement(formatos, _tag("numFmt"), {
        "numFmtId": "167", "formatCode": "0.00%"
    })

    fontes = ET.SubElement(estilos, _tag("fonts"), {"count": "2"})
    ET.SubElement(fontes, _tag("font"))
    fonte_cabecalho = ET.SubElement(fontes, _tag("font"))
    ET.SubElement(fonte_cabecalho, _tag("b"))
    ET.SubElement(fonte_cabecalho, _tag("color"), {"rgb": "FFFFFFFF"})

    preenchimentos = ET.SubElement(estilos, _tag("fills"), {"count": "3"})
    ET.SubElement(preenchimentos, _tag("fill")).append(
        ET.Element(_tag("patternFill"), {"patternType": "none"})
    )
    ET.SubElement(preenchimentos, _tag("fill")).append(
        ET.Element(_tag("patternFill"), {"patternType": "gray125"})
    )
    preenchimento_cabecalho = ET.SubElement(preenchimentos, _tag("fill"))
    padrao = ET.SubElement(
        preenchimento_cabecalho, _tag("patternFill"), {"patternType": "solid"}
    )
    ET.SubElement(padrao, _tag("fgColor"), {"rgb": "FF17365D"})
    ET.SubElement(padrao, _tag("bgColor"), {"indexed": "64"})

    bordas = ET.SubElement(estilos, _tag("borders"), {"count": "2"})
    ET.SubElement(bordas, _tag("border"))
    borda_tabela = ET.SubElement(bordas, _tag("border"))
    for lado in ("left", "right", "top", "bottom"):
        ET.SubElement(borda_tabela, _tag(lado), {"style": "thin"}).append(
            ET.Element(_tag("color"), {"rgb": "FFD5DFEA"})
        )
    ET.SubElement(borda_tabela, _tag("diagonal"))

    ET.SubElement(estilos, _tag("cellStyleXfs"), {"count": "1"}).append(
        ET.Element(_tag("xf"), {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0"})
    )
    formatos_celula = ET.SubElement(estilos, _tag("cellXfs"), {"count": "6"})
    for atributos in (
        {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0", "xfId": "0"},
        {"numFmtId": "0", "fontId": "1", "fillId": "2", "borderId": "1", "xfId": "0", "applyAlignment": "1"},
        {"numFmtId": "164", "fontId": "0", "fillId": "0", "borderId": "1", "xfId": "0", "applyNumberFormat": "1"},
        {"numFmtId": "165", "fontId": "0", "fillId": "0", "borderId": "1", "xfId": "0", "applyNumberFormat": "1"},
        {"numFmtId": "166", "fontId": "0", "fillId": "0", "borderId": "1", "xfId": "0", "applyNumberFormat": "1"},
        {"numFmtId": "167", "fontId": "0", "fillId": "0", "borderId": "1", "xfId": "0", "applyNumberFormat": "1"},
    ):
        ET.SubElement(formatos_celula, _tag("xf"), atributos)

    alinhamentos = ET.SubElement(estilos, _tag("cellStyles"), {"count": "1"})
    ET.SubElement(alinhamentos, _tag("cellStyle"), {
        "name": "Normal", "xfId": "0", "builtinId": "0"
    })
    return ET.tostring(estilos, encoding="utf-8", xml_declaration=True)


def construir_planilha_excel(planilhas):
    usados = set()
    normalizadas = []
    for planilha in planilhas:
        nome = _nome_planilha(planilha.get("nome"), usados)
        linhas = planilha.get("linhas", [])
        if not isinstance(linhas, list) or not linhas:
            continue
        linhas_validas = [
            [str(valor or "") for valor in linha]
            for linha in linhas[:10001]
            if isinstance(linha, list)
        ]
        if linhas_validas:
            normalizadas.append((nome, linhas_validas))

    if not normalizadas:
        raise ValueError("Não há tabelas para exportar.")

    workbook = ET.Element(_tag("workbook"))
    ET.SubElement(workbook, _tag("bookViews")).append(
        ET.Element(_tag("workbookView"), {"xWindow": "0", "yWindow": "0", "windowWidth": "24000", "windowHeight": "12000"})
    )
    folhas = ET.SubElement(workbook, _tag("sheets"))
    relacoes = ET.Element(f"{{{PKG_REL_NS}}}Relationships")

    for indice, (nome, _) in enumerate(normalizadas, start=1):
        rel_id = f"rId{indice}"
        ET.SubElement(folhas, _tag("sheet"), {
            "name": nome, "sheetId": str(indice), f"{{{REL_NS}}}id": rel_id
        })
        ET.SubElement(relacoes, f"{{{PKG_REL_NS}}}Relationship", {
            "Id": rel_id,
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
            "Target": f"worksheets/sheet{indice}.xml"
        })

    estilos_id = f"rId{len(normalizadas) + 1}"
    ET.SubElement(relacoes, f"{{{PKG_REL_NS}}}Relationship", {
        "Id": estilos_id,
        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles",
        "Target": "styles.xml"
    })
    ET.SubElement(workbook, _tag("calcPr"), {"calcId": "191029"})

    tipos = ET.Element(f"{{{CONTENT_NS}}}Types")
    ET.SubElement(tipos, f"{{{CONTENT_NS}}}Default", {
        "Extension": "rels", "ContentType": "application/vnd.openxmlformats-package.relationships+xml"
    })
    ET.SubElement(tipos, f"{{{CONTENT_NS}}}Default", {
        "Extension": "xml", "ContentType": "application/xml"
    })
    ET.SubElement(tipos, f"{{{CONTENT_NS}}}Override", {
        "PartName": "/xl/workbook.xml",
        "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    })
    ET.SubElement(tipos, f"{{{CONTENT_NS}}}Override", {
        "PartName": "/xl/styles.xml",
        "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
    })
    for indice in range(1, len(normalizadas) + 1):
        ET.SubElement(tipos, f"{{{CONTENT_NS}}}Override", {
            "PartName": f"/xl/worksheets/sheet{indice}.xml",
            "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
        })

    arquivo = BytesIO()
    with ZipFile(arquivo, "w", ZIP_DEFLATED) as pacote:
        pacote.writestr("[Content_Types].xml", ET.tostring(tipos, encoding="utf-8", xml_declaration=True))
        pacote.writestr("_rels/.rels", (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="{PKG_REL_NS}">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>'
        ))
        pacote.writestr("xl/workbook.xml", ET.tostring(workbook, encoding="utf-8", xml_declaration=True))
        pacote.writestr("xl/_rels/workbook.xml.rels", ET.tostring(relacoes, encoding="utf-8", xml_declaration=True))
        pacote.writestr("xl/styles.xml", _criar_estilos())

        for indice, (_, linhas) in enumerate(normalizadas, start=1):
            max_colunas = max(len(linha) for linha in linhas)
            max_linha = len(linhas)
            ultima_coluna = _coluna(max_colunas)
            folha = ET.Element(_tag("worksheet"))
            ET.SubElement(folha, _tag("sheetPr")).append(
                ET.Element(_tag("pageSetUpPr"), {"fitToPage": "1"})
            )
            ET.SubElement(folha, _tag("dimension"), {"ref": f"A1:{ultima_coluna}{max_linha}"})
            visualizacao = ET.SubElement(folha, _tag("sheetViews"))
            vista = ET.SubElement(visualizacao, _tag("sheetView"), {"workbookViewId": "0", "showGridLines": "0"})
            ET.SubElement(vista, _tag("pane"), {
                "ySplit": "1", "topLeftCell": "A2",
                "activePane": "bottomLeft", "state": "frozen"
            })
            ET.SubElement(folha, _tag("sheetFormatPr"), {"defaultRowHeight": "18"})

            colunas = ET.SubElement(folha, _tag("cols"))
            for coluna in range(1, max_colunas + 1):
                cabecalho = linhas[0][coluna - 1] if coluna - 1 < len(linhas[0]) else ""
                largura = min(max(len(cabecalho) + 3, 14), 42)
                ET.SubElement(colunas, _tag("col"), {
                    "min": str(coluna), "max": str(coluna),
                    "width": str(largura), "customWidth": "1"
                })

            dados = ET.SubElement(folha, _tag("sheetData"))
            cabecalhos = linhas[0]
            for numero_linha, linha in enumerate(linhas, start=1):
                linha_xml = ET.SubElement(dados, _tag("row"), {
                    "r": str(numero_linha), "customHeight": "1",
                    "ht": "24" if numero_linha == 1 else "18"
                })
                for numero_coluna, valor in enumerate(linha, start=1):
                    referencia = f"{_coluna(numero_coluna)}{numero_linha}"
                    celula = ET.SubElement(linha_xml, _tag("c"), {"r": referencia})
                    if numero_linha == 1:
                        celula.set("s", "1")
                        celula.set("t", "inlineStr")
                        interno = ET.SubElement(celula, _tag("is"))
                        texto_xml = ET.SubElement(interno, _tag("t"))
                        texto_xml.text = valor
                        continue

                    cabecalho = cabecalhos[numero_coluna - 1] if numero_coluna - 1 < len(cabecalhos) else ""
                    tipo, dado = _valor_celula(cabecalho, valor)
                    if tipo == "texto":
                        celula.set("t", "inlineStr")
                        interno = ET.SubElement(celula, _tag("is"))
                        texto_xml = ET.SubElement(interno, _tag("t"))
                        texto_xml.text = dado
                    else:
                        estilos = {"moeda": "2", "data": "3", "mes": "4", "percentual": "5"}
                        if tipo in estilos:
                            celula.set("s", estilos[tipo])
                        valor_xml = ET.SubElement(celula, _tag("v"))
                        valor_xml.text = str(dado)

            if max_linha > 1:
                ET.SubElement(folha, _tag("autoFilter"), {"ref": f"A1:{ultima_coluna}{max_linha}"})
            ET.SubElement(folha, _tag("pageMargins"), {
                "left": "0.25", "right": "0.25", "top": "0.5", "bottom": "0.5",
                "header": "0.2", "footer": "0.2"
            })
            ET.SubElement(folha, _tag("pageSetup"), {
                "paperSize": "9", "orientation": "landscape",
                "fitToWidth": "1", "fitToHeight": "0"
            })
            pacote.writestr(
                f"xl/worksheets/sheet{indice}.xml",
                ET.tostring(folha, encoding="utf-8", xml_declaration=True)
            )

    arquivo.seek(0)
    return arquivo
