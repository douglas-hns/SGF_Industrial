from flask import Flask, render_template, render_template_string, request, redirect, url_for, session, send_file, jsonify
from werkzeug.security import check_password_hash
from pathlib import Path
from banco import conectar, criar_tabelas
from excel_exportacao import construir_planilha_excel
from datetime import date, datetime

app = Flask(__name__)


def formatar_numero_br(valor):
    try:
        return "{:,.2f}".format(float(valor or 0)).replace(",", "X").replace(".", ",").replace("X", ".")
    except (TypeError, ValueError):
        return valor


def formatar_moeda_br(valor):
    return f"R$ {formatar_numero_br(valor)}"


def formatar_data_br(valor):
    if not valor:
        return "—"
    try:
        return date.fromisoformat(str(valor)[:10]).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return valor


def formatar_mes_br(valor):
    try:
        ano, mes = str(valor).split("-")[:2]
        datetime.strptime(f"{ano}-{mes}", "%Y-%m")
        return f"{mes}/{ano}"
    except (TypeError, ValueError):
        return valor


app.jinja_env.filters["numero_br"] = formatar_numero_br
app.jinja_env.filters["moeda_br"] = formatar_moeda_br
app.jinja_env.filters["data_br"] = formatar_data_br
app.jinja_env.filters["mes_br"] = formatar_mes_br

app.secret_key = (
    Path.home() / ".sgf_industrial_secret_key"
).read_text(encoding="utf-8").strip()

# Prepara o banco de dados
criar_tabelas()


# ==========================================
# PROTECAO DE ACESSO AO SGF
# ==========================================

@app.before_request
def proteger_paginas():

    # Permite acessar o login e os arquivos visuais
    if request.endpoint in ("login", "static"):
        return

    usuario_id = session.get("usuario_id")
    empresa_id = session.get("empresa_id")

    # Sem sessao, exige login
    if not usuario_id or not empresa_id:
        session.clear()
        return redirect(url_for("login"))

    conexao = conectar()

    try:
        usuario = conexao.execute("""
            SELECT id, nome, perfil
            FROM usuarios
            WHERE id = ?
              AND empresa_id = ?
              AND ativo = 1
        """, (usuario_id, empresa_id)).fetchone()
    finally:
        conexao.close()

    # Bloqueia usuarios removidos ou desativados
    if usuario is None:
        session.clear()
        return redirect(url_for("login"))

    session["nome"] = usuario["nome"]
    session["perfil"] = usuario["perfil"]


    # Controle de permissoes por perfil
    perfil = usuario["perfil"]

    # Proprietario e Financeiro: acesso completo
    if perfil in ("Proprietario", "Financeiro"):
        return

    # Todos os usuarios podem encerrar a sessao
    if request.endpoint == "logout":
        return

    # Logistica: apenas produtos e movimentacoes de estoque
    if perfil == "Logistica":
        if request.endpoint in ("produtos", "movimentacoes_estoque", "exportar_excel"):
            return

    
    # Comercial: apenas consulta de vendas
    if perfil == "Comercial":
        if request.endpoint == "exportar_excel":
            return
        if request.endpoint == "api_dashboard_vendas":
            return
        if request.endpoint == "vendas" and request.method == "GET":
            return

    # Bloqueia todas as demais paginas
    return "Acesso negado. Voce nao tem permissao para acessar esta pagina.", 403


@app.route("/exportar-excel", methods=["POST"])
def exportar_excel():
    if request.content_length and request.content_length > 5 * 1024 * 1024:
        return "O arquivo selecionado é grande demais para exportar.", 413

    dados = request.get_json(silent=True) or {}
    planilhas = dados.get("planilhas")
    if not isinstance(planilhas, list) or not planilhas or len(planilhas) > 20:
        return "Não há tabelas disponíveis para exportar.", 400

    for planilha in planilhas:
        if not isinstance(planilha, dict) or not isinstance(planilha.get("linhas"), list):
            return "Os dados da planilha estão inválidos.", 400
        linhas = planilha["linhas"]
        if len(linhas) > 10001 or any(
            not isinstance(linha, list) or len(linha) > 100
            or any(len(str(valor or "")) > 10000 for valor in linha)
            for linha in linhas
        ):
            return "A tabela excede os limites de exportação.", 413

    try:
        arquivo = construir_planilha_excel(planilhas)
    except ValueError as erro:
        return str(erro), 400

    nome_arquivo = f"SGF_Exportacao_{date.today().isoformat()}.xlsx"
    return send_file(
        arquivo,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=nome_arquivo
    )




# ==========================================
# CADASTRO E LISTAGEM DE CLIENTES
# ==========================================

@app.route("/clientes", methods=["GET", "POST"])
def clientes():

    if request.method == "POST":

        nome = request.form["nome"]
        documento = request.form["documento"]
        telefone = request.form["telefone"]
        email = request.form["email"]
        endereco = request.form["endereco"]

        conexao = conectar()

        conexao.execute("""
            INSERT INTO clientes
            (empresa_id, nome, documento, telefone, email, endereco)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (1, nome, documento, telefone, email, endereco))

        conexao.commit()
        conexao.close()

        return redirect(url_for("clientes"))

    conexao = conectar()

    lista_clientes = conexao.execute("""
        SELECT * FROM clientes
        WHERE empresa_id = 1
        ORDER BY nome
    """).fetchall()

    conexao.close()

    return render_template("clientes.html", lista_clientes=lista_clientes)


# ==========================================
# EXCLUSÃO DE CLIENTES
# ==========================================

@app.route("/clientes/excluir/<int:id>", methods=["POST"])
def excluir_cliente(id):

    conexao = conectar()

    conexao.execute("""
        DELETE FROM clientes
        WHERE id = ? AND empresa_id = 1
    """, (id,))

    conexao.commit()
    conexao.close()

    return redirect(url_for("clientes"))

# ==========================================
# EDIÇÃO DE CLIENTES
# ==========================================

@app.route("/clientes/editar/<int:id>", methods=["GET", "POST"])
def editar_cliente(id):

    conexao = conectar()

    if request.method == "POST":

        nome = request.form["nome"]
        documento = request.form["documento"]
        telefone = request.form["telefone"]
        email = request.form["email"]
        endereco = request.form["endereco"]

        conexao.execute("""
            UPDATE clientes
            SET nome = ?,
                documento = ?,
                telefone = ?,
                email = ?,
                               endereco = ?
            WHERE id = ? AND empresa_id = 1
        """, (nome, documento, telefone, email, endereco, id))

        conexao.commit()
        conexao.close()

        return redirect(url_for("clientes"))

    cliente = conexao.execute("""
        SELECT * FROM clientes
        WHERE id = ? AND empresa_id = 1
    """, (id,)).fetchone()

    conexao.close()

    if cliente is None:
        return "Cliente não encontrado.", 404

    return render_template(
        "editar_cliente.html",
        cliente=cliente
    )


# ==========================================
# CADASTRO DE EQUIPAMENTOS
# ==========================================

@app.route("/equipamentos", methods=["GET", "POST"])
def equipamentos():

    if request.method == "POST":

        nome = request.form["nome"]
        marca = request.form["marca"]
        modelo = request.form["modelo"]
        numero_serie = request.form["numero_serie"]
        tipo_gas = request.form["tipo_gas"]
        situacao = request.form["situacao"]
        valor_diaria = request.form["valor_diaria"] or 0
        valor_semanal = request.form["valor_semanal"] or 0
        valor_mensal = request.form["valor_mensal"] or 0

        conexao = conectar()

        conexao.execute("""
            INSERT INTO equipamentos (
                empresa_id, nome, marca, modelo,
                numero_serie, tipo_gas, situacao,
                valor_diaria, valor_semanal, valor_mensal
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            1, nome, marca, modelo, numero_serie,
            tipo_gas, situacao, valor_diaria,
            valor_semanal, valor_mensal
        ))

        conexao.commit()
        conexao.close()

        return redirect(url_for("equipamentos"))

    conexao = conectar()

    lista_equipamentos = conexao.execute("""
        SELECT * FROM equipamentos
        WHERE empresa_id = 1
        ORDER BY nome
    """).fetchall()

    conexao.close()

    return render_template("equipamentos.html", lista_equipamentos=lista_equipamentos)



# ==========================================
# EXCLUSÃO DE EQUIPAMENTOS
# ==========================================

@app.route("/equipamentos/excluir/<int:id>", methods=["POST"])
def excluir_equipamento(id):

    conexao = conectar()

    conexao.execute("""
        DELETE FROM equipamentos
        WHERE id = ? AND empresa_id = 1
    """, (id,))

    conexao.commit()
    conexao.close()

    return redirect(url_for("equipamentos"))

# ==========================================
# EDIÇÃO DE EQUIPAMENTOS
# ==========================================

@app.route("/equipamentos/editar/<int:id>", methods=["GET", "POST"])
def editar_equipamento(id):

    conexao = conectar()

    if request.method == "POST":

        nome = request.form["nome"]
        marca = request.form["marca"]
        modelo = request.form["modelo"]
        numero_serie = request.form["numero_serie"]
        tipo_gas = request.form["tipo_gas"]
        situacao = request.form["situacao"]
        valor_diaria = request.form["valor_diaria"] or 0
        valor_semanal = request.form["valor_semanal"] or 0
        valor_mensal = request.form["valor_mensal"] or 0

        conexao.execute("""
            UPDATE equipamentos
            SET nome = ?,
                marca = ?,
                modelo = ?,
                numero_serie = ?,
                tipo_gas = ?,
                situacao = ?,
                valor_diaria = ?,
                valor_semanal = ?,
                valor_mensal = ?
            WHERE id = ? AND empresa_id = 1
        """, (
            nome, marca, modelo, numero_serie,
            tipo_gas, situacao, valor_diaria,
            valor_semanal, valor_mensal, id
        ))

        conexao.commit()
        conexao.close()

        return redirect(url_for("equipamentos"))

    equipamento = conexao.execute("""
        SELECT * FROM equipamentos
        WHERE id = ? AND empresa_id = 1
    """, (id,)).fetchone()

    conexao.close()

    if equipamento is None:
        return "Equipamento não encontrado.", 404

    return render_template(
        "editar_equipamento.html",
        equipamento=equipamento
    )

# ==========================================
# CADASTRO DE PRODUTOS
# ==========================================



@app.route("/produtos", methods=["GET", "POST"])
def produtos():

    conexao = conectar()

    if request.method == "POST":

        codigo = request.form["codigo"].strip()
        nome = request.form["nome"].strip()
        descricao = request.form["descricao"].strip()
        categoria = request.form["categoria"].strip()
        preco_venda = request.form["preco_venda"] or 0
        quantidade_estoque = request.form["quantidade_estoque"] or 0
        estoque_minimo = request.form["estoque_minimo"] or 0

        try:
            conexao.execute("""
                INSERT INTO produtos (
                    empresa_id, codigo, nome, descricao,
                    categoria, preco_venda,
                    quantidade_estoque, estoque_minimo
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                1, codigo, nome, descricao,
                categoria, float(preco_venda),
                int(quantidade_estoque), int(estoque_minimo)
            ))

            conexao.commit()
            conexao.close()

            return redirect(url_for("produtos"))

        except Exception as erro:
            conexao.close()
            return f"Erro ao cadastrar produto: {erro}"

    busca = request.args.get("busca", "").strip()
    categoria_filtro = request.args.get("categoria", "").strip()

    consulta = """
        SELECT * FROM produtos
        WHERE empresa_id = 1
    """

    parametros = []

    if busca:
        consulta += " AND (nome LIKE ? OR codigo LIKE ?)"
        parametros.extend([f"%{busca}%", f"%{busca}%"])

    if categoria_filtro:
        consulta += " AND categoria = ?"
        parametros.append(categoria_filtro)

    consulta += " ORDER BY nome"

    lista_produtos = conexao.execute(
        consulta, parametros
    ).fetchall()

    categorias = conexao.execute("""
        SELECT DISTINCT categoria
        FROM produtos
        WHERE empresa_id = 1
        AND categoria IS NOT NULL
        AND categoria != ''
        ORDER BY categoria
    """).fetchall()

    conexao.close()

    return render_template(
        "produtos.html",
        lista_produtos=lista_produtos,
        busca=busca,
        categorias=categorias,
        categoria_filtro=categoria_filtro
    )



# ==========================================
# MOVIMENTAÇÕES DE ESTOQUE
# ==========================================


@app.route("/movimentacoes-estoque", methods=["GET", "POST"])
def movimentacoes_estoque():

    conexao = conectar()

    if request.method == "POST":

        produto_id = request.form["produto_id"]
        tipo = request.form["tipo"]
        quantidade = request.form["quantidade"]
        motivo = request.form["motivo"].strip()

        if tipo not in ("Entrada", "Saída"):
            conexao.close()
            return "Tipo de movimentação inválido."

        try:
            quantidade = int(quantidade)

            if quantidade <= 0:
                conexao.close()
                return "A quantidade deve ser maior que zero."

            produto = conexao.execute("""
                SELECT * FROM produtos
                WHERE id = ? AND empresa_id = 1
            """, (produto_id,)).fetchone()

            if produto is None:
                conexao.close()
                return "Produto não encontrado."

            saldo_atual = produto["quantidade_estoque"]

            if tipo == "Saída" and quantidade > saldo_atual:
                conexao.close()
                return (
                    f"Estoque insuficiente! "
                    f"Disponível: {saldo_atual} unidade(s)."
                )

            if tipo == "Entrada":
                conexao.execute("""
                    UPDATE produtos
                    SET quantidade_estoque = quantidade_estoque + ?
                    WHERE id = ? AND empresa_id = 1
                """, (quantidade, produto_id))

            else:
                conexao.execute("""
                    UPDATE produtos
                    SET quantidade_estoque = quantidade_estoque - ?
                    WHERE id = ?
                    AND empresa_id = 1
                    AND quantidade_estoque >= ?
                """, (quantidade, produto_id, quantidade))

                if conexao.execute("SELECT changes()").fetchone()[0] == 0:
                    conexao.rollback()
                    conexao.close()
                    return "Estoque insuficiente para essa saída."

            conexao.execute("""
                INSERT INTO movimentacoes_estoque (
                    empresa_id, produto_id, tipo,
                    quantidade, motivo, data_movimentacao
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                1,
                produto_id,
                tipo,
                quantidade,
                motivo,
                date.today().isoformat()
            ))

            conexao.commit()
            conexao.close()

            return redirect(url_for("movimentacoes_estoque"))

        except ValueError:
            conexao.close()
            return "Informe uma quantidade inteira válida."

        except Exception as erro:
            conexao.rollback()
            conexao.close()
            return f"Erro na movimentação: {erro}"

    lista_produtos = conexao.execute("""
        SELECT * FROM produtos
        WHERE empresa_id = 1
        ORDER BY nome
    """).fetchall()

    historico = conexao.execute("""
        SELECT movimentacoes_estoque.*,
               produtos.nome AS produto_nome,
               produtos.codigo AS produto_codigo
        FROM movimentacoes_estoque
        JOIN produtos
            ON produtos.id = movimentacoes_estoque.produto_id
        WHERE movimentacoes_estoque.empresa_id = 1
        ORDER BY movimentacoes_estoque.id DESC
    """).fetchall()

    conexao.close()

    return render_template(
        "movimentacoes.html",
        lista_produtos=lista_produtos,
        historico=historico,
    )

# ==========================================
# PAINEL PRINCIPAL
# ==========================================


@app.route("/rh", methods=["GET", "POST"])
def recursos_humanos():
    from datetime import datetime
    from hmac import compare_digest
    from math import isfinite
    from secrets import token_urlsafe

    empresa_id = session["empresa_id"]
    conexao = conectar()
    secao = request.args.get("secao", "inicio")
    if secao not in ("inicio", "colaboradores", "ponto_beneficios", "comissoes"):
        secao = "inicio"

    if request.method == "POST":
        token = request.form.get("csrf_token", "")
        token_esperado = session.get("csrf_rh", "")
        if not token or not token_esperado or not compare_digest(
            token, token_esperado
        ):
            conexao.close()
            return "Solicitação não autorizada.", 403

        acao = request.form.get("acao", "")

        if acao == "percentual_comissao":
            try:
                percentual = float(
                    request.form.get("percentual_comissao", "")
                )
                percentual_locacao_texto = request.form.get(
                    "percentual_comissao_locacao", ""
                ).strip()
                percentual_locacao = (
                    float(percentual_locacao_texto)
                    if percentual_locacao_texto else None
                )
            except (TypeError, ValueError):
                conexao.close()
                return "Informe percentuais válidos.", 400

            base_comissao = request.form.get("base_comissao", "empresa").strip()

            if (
                not isfinite(percentual) or percentual < 0 or percentual > 100
                or (percentual_locacao is not None and (
                    not isfinite(percentual_locacao)
                    or percentual_locacao < 0
                    or percentual_locacao > 100
                ))
            ):
                conexao.close()
                return "Os percentuais devem ficar entre 0 e 100.", 400
            if base_comissao not in ("empresa", "individual"):
                conexao.close()
                return "Selecione uma base válida para a comissão de vendas.", 400

            configuracao = conexao.execute("""
                SELECT empresa_id FROM rh_configuracoes
                WHERE empresa_id = ?
            """, (empresa_id,)).fetchone()

            if configuracao:
                conexao.execute("""
                    UPDATE rh_configuracoes
                    SET percentual_comissao = ?,
                        base_comissao = ?,
                        percentual_comissao_locacao = ?
                    WHERE empresa_id = ?
                """, (
                    percentual, base_comissao,
                    percentual_locacao, empresa_id
                ))
            else:
                conexao.execute("""
                    INSERT INTO rh_configuracoes (
                        empresa_id, percentual_comissao, base_comissao,
                        percentual_comissao_locacao
                    )
                    VALUES (?, ?, ?, ?)
                """, (
                    empresa_id, percentual, base_comissao,
                    percentual_locacao
                ))

            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="comissoes"))

        if acao == "colaborador":
            from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

            nome = request.form.get("nome", "").strip()
            documento = request.form.get("documento", "").strip()
            cargo = request.form.get("cargo", "").strip()
            data_admissao = request.form.get("data_admissao", "").strip()
            telefone = request.form.get("telefone", "").strip()
            tipo_contratacao = request.form.get("tipo_contratacao", "").strip().upper()
            try:
                remuneracao_mensal = Decimal(
                    request.form.get("remuneracao_mensal", "").strip().replace(",", ".")
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            except (InvalidOperation, TypeError, ValueError):
                conexao.close()
                return "Informe uma remuneração mensal válida.", 400
            comissionado = 1 if request.form.get("comissionado") == "1" else 0
            comissionado_locacao = (
                1 if request.form.get("comissionado_locacao") == "1" else 0
            )

            if not nome or not cargo:
                conexao.close()
                return "Informe o nome e o cargo do colaborador.", 400
            if tipo_contratacao not in ("CLT", "PJ"):
                conexao.close()
                return "Selecione se o colaborador é CLT ou PJ.", 400
            if not remuneracao_mensal.is_finite() or remuneracao_mensal < 0:
                conexao.close()
                return "A remuneração mensal deve ser um valor válido e não negativo.", 400

            conexao.execute("""
                INSERT INTO colaboradores (
                    empresa_id, nome, documento, cargo,
                    data_admissao, telefone, tipo_contratacao,
                    remuneracao_mensal, situacao, comissionado,
                    comissionado_locacao
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Ativo', ?, ?)
            """, (
                empresa_id, nome, documento, cargo,
                data_admissao or None, telefone, tipo_contratacao,
                float(remuneracao_mensal), comissionado, comissionado_locacao
            ))
            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="colaboradores"))

        if acao == "comissoes_colaborador":
            try:
                colaborador_id = int(request.form.get("colaborador_id", ""))
            except (TypeError, ValueError):
                conexao.close()
                return "Colaborador inválido.", 400

            atualizado = conexao.execute("""
                UPDATE colaboradores
                SET comissionado = ?, comissionado_locacao = ?
                WHERE id = ? AND empresa_id = ?
            """, (
                1 if request.form.get("comissionado") == "1" else 0,
                1 if request.form.get("comissionado_locacao") == "1" else 0,
                colaborador_id, empresa_id
            ))
            if not atualizado.rowcount:
                conexao.close()
                return "Colaborador não encontrado.", 404
            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="colaboradores"))

        if acao == "situacao_colaborador":
            try:
                colaborador_id = int(request.form.get("colaborador_id", ""))
            except (TypeError, ValueError):
                conexao.close()
                return "Colaborador inválido.", 400

            situacao = request.form.get("situacao", "").strip()
            if situacao not in ("Ativo", "Inativo"):
                conexao.close()
                return "Situação inválida para o colaborador.", 400

            atualizado = conexao.execute("""
                UPDATE colaboradores
                SET situacao = ?
                WHERE id = ? AND empresa_id = ?
            """, (situacao, colaborador_id, empresa_id))
            if not atualizado.rowcount:
                conexao.close()
                return "Colaborador não encontrado.", 404

            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="colaboradores"))

        if acao == "ponto":
            try:
                colaborador_id = int(request.form.get("colaborador_id", ""))
                competencia = request.form.get("competencia", "").strip()
                datetime.strptime(competencia, "%Y-%m")
                horas_normais = float(request.form.get("horas_normais", "0"))
                horas_extras = float(request.form.get("horas_extras", "0"))
                faltas_horas = float(request.form.get("faltas_horas", "0"))
                atrasos_minutos = int(request.form.get("atrasos_minutos", "0"))
            except (TypeError, ValueError):
                conexao.close()
                return "Confira o colaborador, o mês e os valores informados.", 400

            valores = (
                horas_normais, horas_extras, faltas_horas
            )
            if (
                colaborador_id <= 0
                or atrasos_minutos < 0
                or any(not isfinite(valor) or valor < 0 for valor in valores)
            ):
                conexao.close()
                return "Os valores do ponto devem ser iguais ou maiores que zero.", 400

            colaborador = conexao.execute("""
                SELECT id FROM colaboradores
                WHERE id = ? AND empresa_id = ?
            """, (colaborador_id, empresa_id)).fetchone()
            if colaborador is None:
                conexao.close()
                return "Colaborador não encontrado.", 404

            observacoes = request.form.get("observacoes", "").strip()
            registro = conexao.execute("""
                SELECT id FROM rh_ponto
                WHERE empresa_id = ? AND colaborador_id = ?
                  AND competencia = ?
            """, (empresa_id, colaborador_id, competencia)).fetchone()

            if registro:
                conexao.execute("""
                    UPDATE rh_ponto
                    SET horas_normais = ?, horas_extras = ?,
                        faltas_horas = ?, atrasos_minutos = ?,
                        observacoes = ?
                    WHERE id = ? AND empresa_id = ?
                """, (
                    horas_normais, horas_extras, faltas_horas,
                    atrasos_minutos, observacoes, registro["id"], empresa_id
                ))
            else:
                conexao.execute("""
                    INSERT INTO rh_ponto (
                        empresa_id, colaborador_id, competencia,
                        horas_normais, horas_extras, faltas_horas,
                        atrasos_minutos, observacoes
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    empresa_id, colaborador_id, competencia,
                    horas_normais, horas_extras, faltas_horas,
                    atrasos_minutos, observacoes
                ))

            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="ponto_beneficios"))

        if acao == "beneficios":
            try:
                colaborador_id = int(request.form.get("colaborador_id", ""))
                competencia = request.form.get("competencia", "").strip()
                datetime.strptime(competencia, "%Y-%m")
                vale_transporte = float(
                    request.form.get("vale_transporte", "0")
                )
                vale_alimentacao = float(
                    request.form.get("vale_alimentacao", "0")
                )
            except (TypeError, ValueError):
                conexao.close()
                return "Confira o colaborador, o mês e os valores dos benefícios.", 400

            if (
                colaborador_id <= 0
                or not isfinite(vale_transporte)
                or not isfinite(vale_alimentacao)
                or vale_transporte < 0
                or vale_alimentacao < 0
            ):
                conexao.close()
                return "Os valores dos benefícios devem ser iguais ou maiores que zero.", 400

            colaborador = conexao.execute("""
                SELECT id FROM colaboradores
                WHERE id = ? AND empresa_id = ?
            """, (colaborador_id, empresa_id)).fetchone()
            if colaborador is None:
                conexao.close()
                return "Colaborador não encontrado.", 404

            observacoes = request.form.get("observacoes_beneficios", "").strip()
            tipos_lancados = {
                registro["tipo"]
                for registro in conexao.execute("""
                    SELECT tipo FROM rh_beneficios_lancamentos
                    WHERE empresa_id = ? AND competencia = ?
                """, (empresa_id, competencia)).fetchall()
            }
            tipos_lancados_colaborador = {
                registro["tipo"]
                for registro in conexao.execute("""
                    SELECT tipo FROM rh_beneficios_contas_pagar
                    WHERE empresa_id = ? AND colaborador_id = ?
                      AND competencia = ?
                """, (empresa_id, colaborador_id, competencia)).fetchall()
            }
            tipos_bloqueados = tipos_lancados | tipos_lancados_colaborador
            existente = conexao.execute("""
                SELECT id, vale_transporte, vale_alimentacao
                FROM rh_beneficios
                WHERE empresa_id = ? AND colaborador_id = ?
                  AND competencia = ?
            """, (empresa_id, colaborador_id, competencia)).fetchone()

            if existente:
                if (
                    "Vale-transporte" in tipos_bloqueados
                    and round(float(existente["vale_transporte"]), 2)
                    != round(vale_transporte, 2)
                ):
                    conexao.close()
                    return "O vale-transporte deste mês já foi lançado e não pode ser alterado.", 409
                if (
                    "Vale-alimentação" in tipos_bloqueados
                    and round(float(existente["vale_alimentacao"]), 2)
                    != round(vale_alimentacao, 2)
                ):
                    conexao.close()
                    return "O vale-alimentação deste mês já foi lançado e não pode ser alterado.", 409
            else:
                if "Vale-transporte" in tipos_lancados and vale_transporte > 0:
                    conexao.close()
                    return "O total de vale-transporte deste mês já foi lançado.", 409
                if "Vale-alimentação" in tipos_lancados and vale_alimentacao > 0:
                    conexao.close()
                    return "O total de vale-alimentação deste mês já foi lançado.", 409

            if existente:
                conexao.execute("""
                    UPDATE rh_beneficios
                    SET vale_transporte = ?, vale_alimentacao = ?,
                        observacoes = ?
                    WHERE id = ? AND empresa_id = ?
                """, (
                    vale_transporte, vale_alimentacao, observacoes,
                    existente["id"], empresa_id
                ))
            else:
                conexao.execute("""
                    INSERT INTO rh_beneficios (
                        empresa_id, colaborador_id, competencia,
                        vale_transporte, vale_alimentacao, observacoes
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    empresa_id, colaborador_id, competencia,
                    vale_transporte, vale_alimentacao, observacoes
                ))

            conexao.commit()
            conexao.close()
            return redirect(url_for(
                "recursos_humanos", secao="ponto_beneficios",
                mes_beneficios=competencia
            ))

        if acao == "lancar_beneficios":
            competencia = request.form.get("competencia", "").strip()
            try:
                datetime.strptime(competencia, "%Y-%m")
                vencimento_transporte = request.form.get(
                    "vencimento_transporte", ""
                ).strip()
                vencimento_alimentacao = request.form.get(
                    "vencimento_alimentacao", ""
                ).strip()
                if vencimento_transporte:
                    datetime.strptime(vencimento_transporte, "%Y-%m-%d")
                if vencimento_alimentacao:
                    datetime.strptime(vencimento_alimentacao, "%Y-%m-%d")
            except (TypeError, ValueError):
                conexao.close()
                return "Confira o mês de referência e as datas de vencimento.", 400

            conexao.execute("BEGIN IMMEDIATE")
            tipos_lancados_legados = {
                registro["tipo"]
                for registro in conexao.execute("""
                SELECT tipo FROM rh_beneficios_lancamentos
                WHERE empresa_id = ? AND competencia = ?
                """, (empresa_id, competencia)).fetchall()
            }
            registros_beneficios = conexao.execute("""
                SELECT b.*, c.nome AS colaborador_nome
                FROM rh_beneficios AS b
                JOIN colaboradores AS c
                  ON c.id = b.colaborador_id AND c.empresa_id = b.empresa_id
                WHERE b.empresa_id = ? AND b.competencia = ?
                ORDER BY c.nome
            """, (empresa_id, competencia)).fetchall()

            pendentes = []
            for beneficio in registros_beneficios:
                for tipo, campo_valor, vencimento in (
                    ("Vale-transporte", "vale_transporte", vencimento_transporte),
                    ("Vale-alimentação", "vale_alimentacao", vencimento_alimentacao),
                ):
                    valor = float(beneficio[campo_valor] or 0)
                    if valor <= 0 or tipo in tipos_lancados_legados:
                        continue

                    ja_lancado = conexao.execute("""
                        SELECT id FROM rh_beneficios_contas_pagar
                        WHERE empresa_id = ? AND colaborador_id = ?
                          AND competencia = ? AND tipo = ?
                    """, (
                        empresa_id, beneficio["colaborador_id"],
                        competencia, tipo
                    )).fetchone()
                    if not ja_lancado:
                        pendentes.append((beneficio, tipo, valor, vencimento))

            if not pendentes:
                conexao.rollback()
                conexao.close()
                return "Não há benefícios pendentes de lançamento neste mês.", 409

            if any(not vencimento for _, _, _, vencimento in pendentes):
                conexao.rollback()
                conexao.close()
                return "Informe o vencimento de cada benefício com valor pendente.", 400

            try:
                for beneficio, tipo, valor, vencimento in pendentes:
                    cursor_conta = conexao.execute("""
                        INSERT INTO contas_pagar (
                            empresa_id, descricao, categoria, fornecedor,
                            valor, data_emissao, data_vencimento,
                            situacao, observacoes
                        )
                        VALUES (?, ?, 'Benefícios', ?, ?, ?, ?, 'Pendente', ?)
                    """, (
                        empresa_id,
                        f"{tipo} - {beneficio['colaborador_nome']} - {competencia}",
                        beneficio["colaborador_nome"],
                        valor,
                        date.today().isoformat(),
                        vencimento,
                        f"Benefício individual do colaborador "
                        f"{beneficio['colaborador_nome']}. "
                        "Competência e detalhamento registrados no RH."
                    ))

                    conexao.execute("""
                        INSERT INTO rh_beneficios_contas_pagar (
                            empresa_id, colaborador_id, competencia,
                            tipo, conta_pagar_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                    """, (
                        empresa_id, beneficio["colaborador_id"],
                        competencia, tipo,
                        cursor_conta.lastrowid
                    ))

                conexao.commit()
            except Exception:
                conexao.rollback()
                conexao.close()
                raise

            conexao.close()
            return redirect(url_for(
                "recursos_humanos", secao="ponto_beneficios",
                mes_beneficios=competencia
            ))

        if acao == "aprovar_comissoes":
            try:
                colaborador_id = int(request.form.get("colaborador_id", ""))
                competencia = request.form.get("competencia", "").strip()
                origem_comissao = request.form.get("origem_comissao", "")
                datetime.strptime(competencia, "%Y-%m")
            except (TypeError, ValueError):
                conexao.close()
                return "Confira o colaborador e o mês das comissões.", 400

            origens_validas = (
                "vendas_individual", "vendas_empresa", "locacoes_empresa"
            )
            if origem_comissao not in origens_validas:
                conexao.close()
                return "Selecione uma origem de comissão válida.", 400

            conexao.execute("BEGIN IMMEDIATE")
            if origem_comissao == "vendas_individual":
                pendentes = conexao.execute("""
                    SELECT COUNT(*) AS quantidade, COALESCE(SUM(valor), 0) AS total
                    FROM comissoes
                    WHERE empresa_id = ? AND colaborador_id = ?
                      AND competencia = ?
                      AND situacao = 'Pendente de conferência'
                      AND fechamento_id IS NULL
                """, (empresa_id, colaborador_id, competencia)).fetchone()
            else:
                pendentes = conexao.execute("""
                    SELECT COUNT(*) AS quantidade, COALESCE(SUM(valor), 0) AS total
                    FROM rh_comissoes_itens
                    WHERE empresa_id = ? AND colaborador_id = ?
                      AND competencia = ? AND origem = ?
                      AND situacao = 'Pendente de conferência'
                      AND fechamento_id IS NULL
                """, (
                    empresa_id, colaborador_id, competencia, origem_comissao
                )).fetchone()

            if pendentes["quantidade"] == 0:
                conexao.rollback()
                conexao.close()
                return "Não há comissões pendentes desse colaborador neste mês.", 409

            colaborador = conexao.execute("""
                SELECT nome FROM colaboradores
                WHERE id = ? AND empresa_id = ?
            """, (colaborador_id, empresa_id)).fetchone()
            if colaborador is None:
                conexao.rollback()
                conexao.close()
                return "Colaborador não encontrado.", 404

            fechamento = conexao.execute("""
                INSERT INTO rh_comissoes_fechamentos (
                    empresa_id, colaborador_id, competencia, valor,
                    quantidade_vendas, situacao, origem_comissao
                )
                VALUES (?, ?, ?, ?, ?, 'Conferida', ?)
            """, (
                empresa_id, colaborador_id, competencia,
                float(pendentes["total"]), pendentes["quantidade"],
                origem_comissao
            ))
            if origem_comissao == "vendas_individual":
                conexao.execute("""
                    UPDATE comissoes
                    SET situacao = 'Conferida', fechamento_id = ?
                    WHERE empresa_id = ? AND colaborador_id = ?
                      AND competencia = ?
                      AND situacao = 'Pendente de conferência'
                      AND fechamento_id IS NULL
                """, (
                    fechamento.lastrowid, empresa_id,
                    colaborador_id, competencia
                ))
            else:
                conexao.execute("""
                    UPDATE rh_comissoes_itens
                    SET situacao = 'Conferida', fechamento_id = ?
                    WHERE empresa_id = ? AND colaborador_id = ?
                      AND competencia = ? AND origem = ?
                      AND situacao = 'Pendente de conferência'
                      AND fechamento_id IS NULL
                """, (
                    fechamento.lastrowid, empresa_id, colaborador_id,
                    competencia, origem_comissao
                ))
            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="comissoes"))

        if acao == "lancar_comissao":
            try:
                fechamento_id = int(request.form.get("fechamento_id", ""))
                vencimento = request.form.get("data_vencimento", "").strip()
                datetime.strptime(vencimento, "%Y-%m-%d")
            except (TypeError, ValueError):
                conexao.close()
                return "Informe um vencimento válido para a comissão.", 400

            conexao.execute("BEGIN IMMEDIATE")
            fechamento = conexao.execute("""
                SELECT f.*, c.nome AS colaborador_nome
                FROM rh_comissoes_fechamentos AS f
                JOIN colaboradores AS c
                  ON c.id = f.colaborador_id AND c.empresa_id = f.empresa_id
                WHERE f.id = ? AND f.empresa_id = ?
                  AND f.situacao = 'Conferida'
                  AND f.conta_pagar_id IS NULL
            """, (fechamento_id, empresa_id)).fetchone()
            if fechamento is None:
                conexao.rollback()
                conexao.close()
                return "Esta comissão não está disponível para lançamento.", 409

            try:
                conta = conexao.execute("""
                    INSERT INTO contas_pagar (
                        empresa_id, descricao, categoria, fornecedor,
                        valor, data_emissao, data_vencimento,
                        situacao, observacoes
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'Pendente', ?)
                """, (
                    empresa_id,
                    (
                        "Comissão de locação" if fechamento["origem_comissao"] == "locacoes_empresa"
                        else "Comissão de vendas"
                    ) + f" - {fechamento['colaborador_nome']} - "
                    f"{fechamento['competencia']}",
                    (
                        "Comissões de locação" if fechamento["origem_comissao"] == "locacoes_empresa"
                        else "Comissões comerciais"
                    ),
                    fechamento["colaborador_nome"],
                    fechamento["valor"],
                    date.today().isoformat(),
                    vencimento,
                    f"Total de {fechamento['quantidade_vendas']} "
                    f"{'locação(ões)' if fechamento['origem_comissao'] == 'locacoes_empresa' else 'venda(s)'}, "
                    f"conferido no RH para {fechamento['competencia']}."
                ))

                conexao.execute("""
                    UPDATE rh_comissoes_fechamentos
                    SET situacao = 'Lançada', conta_pagar_id = ?
                    WHERE id = ? AND empresa_id = ?
                """, (conta.lastrowid, fechamento_id, empresa_id))
                if fechamento["origem_comissao"] == "vendas_individual":
                    conexao.execute("""
                        UPDATE comissoes
                        SET situacao = 'Lançada', conta_pagar_id = ?
                        WHERE fechamento_id = ? AND empresa_id = ?
                    """, (conta.lastrowid, fechamento_id, empresa_id))
                else:
                    conexao.execute("""
                        UPDATE rh_comissoes_itens
                        SET situacao = 'Lançada', conta_pagar_id = ?
                        WHERE fechamento_id = ? AND empresa_id = ?
                    """, (conta.lastrowid, fechamento_id, empresa_id))
                conexao.commit()
            except Exception:
                conexao.rollback()
                conexao.close()
                raise

            conexao.close()
            return redirect(url_for("recursos_humanos", secao="comissoes"))

        conexao.close()
        return "Operação de RH inválida.", 400

    colaboradores = conexao.execute("""
        SELECT id, nome, documento, cargo, data_admissao, telefone,
               tipo_contratacao, remuneracao_mensal, situacao,
               comissionado, comissionado_locacao
        FROM colaboradores
        WHERE empresa_id = ?
        ORDER BY CASE WHEN situacao = 'Ativo' THEN 0 ELSE 1 END, nome
    """, (empresa_id,)).fetchall()

    colaboradores_ativos = conexao.execute("""
        SELECT id, nome
        FROM colaboradores
        WHERE empresa_id = ? AND situacao = 'Ativo'
        ORDER BY nome
    """, (empresa_id,)).fetchall()

    configuracao = conexao.execute("""
        SELECT percentual_comissao, base_comissao,
               percentual_comissao_locacao
        FROM rh_configuracoes
        WHERE empresa_id = ?
    """, (empresa_id,)).fetchone()
    percentual_comissao = (
        configuracao["percentual_comissao"] if configuracao else None
    )
    base_comissao = (
        configuracao["base_comissao"] if configuracao else "empresa"
    )
    percentual_comissao_locacao = (
        configuracao["percentual_comissao_locacao"]
        if configuracao else None
    )

    comissoes = conexao.execute("""
        SELECT cm.competencia, cm.venda_id AS referencia_id,
               'Vendas individuais' AS origem_label,
               cm.percentual, cm.valor, cm.situacao,
               c.nome AS colaborador_nome
        FROM comissoes AS cm
        JOIN colaboradores AS c
          ON c.id = cm.colaborador_id AND c.empresa_id = cm.empresa_id
        WHERE cm.empresa_id = ?
        UNION ALL
        SELECT item.competencia,
               COALESCE(item.venda_id, item.locacao_id) AS referencia_id,
               CASE item.origem
                   WHEN 'vendas_empresa' THEN 'Vendas da empresa'
                   ELSE 'Locações da empresa'
               END AS origem_label,
               item.percentual, item.valor, item.situacao,
               c.nome AS colaborador_nome
        FROM rh_comissoes_itens AS item
        JOIN colaboradores AS c
          ON c.id = item.colaborador_id AND c.empresa_id = item.empresa_id
        WHERE item.empresa_id = ?
        ORDER BY competencia DESC, colaborador_nome, referencia_id DESC
        LIMIT 100
    """, (empresa_id, empresa_id)).fetchall()

    comissoes_pendentes = conexao.execute("""
        SELECT c.id AS colaborador_id, c.nome AS colaborador_nome,
               cm.competencia, COUNT(*) AS quantidade_operacoes,
               COALESCE(SUM(cm.valor), 0) AS valor_total,
               'vendas_individual' AS origem_comissao,
               'Vendas individuais' AS origem_label
        FROM comissoes AS cm
        JOIN colaboradores AS c
          ON c.id = cm.colaborador_id AND c.empresa_id = cm.empresa_id
        WHERE cm.empresa_id = ?
          AND cm.situacao = 'Pendente de conferência'
          AND cm.fechamento_id IS NULL
        GROUP BY c.id, c.nome, cm.competencia
        UNION ALL
        SELECT c.id AS colaborador_id, c.nome AS colaborador_nome,
               item.competencia, COUNT(*) AS quantidade_operacoes,
               COALESCE(SUM(item.valor), 0) AS valor_total,
               item.origem AS origem_comissao,
               CASE item.origem
                   WHEN 'vendas_empresa' THEN 'Vendas da empresa'
                   ELSE 'Locações da empresa'
               END AS origem_label
        FROM rh_comissoes_itens AS item
        JOIN colaboradores AS c
          ON c.id = item.colaborador_id AND c.empresa_id = item.empresa_id
        WHERE item.empresa_id = ?
          AND item.situacao = 'Pendente de conferência'
          AND item.fechamento_id IS NULL
        GROUP BY c.id, c.nome, item.competencia, item.origem
        ORDER BY competencia DESC, colaborador_nome
    """, (empresa_id, empresa_id)).fetchall()

    fechamentos_comissoes = conexao.execute("""
        SELECT f.*, c.nome AS colaborador_nome,
               cp.situacao AS situacao_conta
        FROM rh_comissoes_fechamentos AS f
        JOIN colaboradores AS c
          ON c.id = f.colaborador_id AND c.empresa_id = f.empresa_id
        LEFT JOIN contas_pagar AS cp
          ON cp.id = f.conta_pagar_id AND cp.empresa_id = f.empresa_id
        WHERE f.empresa_id = ?
        ORDER BY f.competencia DESC, c.nome, f.id DESC
        LIMIT 100
    """, (empresa_id,)).fetchall()

    registros_ponto = conexao.execute("""
        SELECT p.*, c.nome AS colaborador_nome
        FROM rh_ponto AS p
        JOIN colaboradores AS c
          ON c.id = p.colaborador_id AND c.empresa_id = p.empresa_id
        WHERE p.empresa_id = ?
        ORDER BY p.competencia DESC, c.nome
        LIMIT 100
    """, (empresa_id,)).fetchall()

    mes_beneficios = request.args.get("mes_beneficios", date.today().strftime("%Y-%m"))
    try:
        datetime.strptime(mes_beneficios, "%Y-%m")
    except ValueError:
        mes_beneficios = date.today().strftime("%Y-%m")

    beneficios = conexao.execute("""
        SELECT b.*, c.nome AS colaborador_nome,
               cp_vt.id AS conta_transporte_id,
               cp_vt.situacao AS situacao_transporte,
               cp_va.id AS conta_alimentacao_id,
               cp_va.situacao AS situacao_alimentacao
        FROM rh_beneficios AS b
        JOIN colaboradores AS c
          ON c.id = b.colaborador_id AND c.empresa_id = b.empresa_id
        LEFT JOIN rh_beneficios_contas_pagar AS l_vt
          ON l_vt.empresa_id = b.empresa_id
          AND l_vt.colaborador_id = b.colaborador_id
          AND l_vt.competencia = b.competencia
          AND l_vt.tipo = 'Vale-transporte'
        LEFT JOIN contas_pagar AS cp_vt
          ON cp_vt.id = l_vt.conta_pagar_id
          AND cp_vt.empresa_id = b.empresa_id
        LEFT JOIN rh_beneficios_contas_pagar AS l_va
          ON l_va.empresa_id = b.empresa_id
          AND l_va.colaborador_id = b.colaborador_id
          AND l_va.competencia = b.competencia
          AND l_va.tipo = 'Vale-alimentação'
        LEFT JOIN contas_pagar AS cp_va
          ON cp_va.id = l_va.conta_pagar_id
          AND cp_va.empresa_id = b.empresa_id
        WHERE b.empresa_id = ? AND b.competencia = ?
        ORDER BY c.nome
    """, (empresa_id, mes_beneficios)).fetchall()

    totais_beneficios = conexao.execute("""
        SELECT COALESCE(SUM(vale_transporte), 0) AS vale_transporte,
               COALESCE(SUM(vale_alimentacao), 0) AS vale_alimentacao
        FROM rh_beneficios
        WHERE empresa_id = ? AND competencia = ?
    """, (empresa_id, mes_beneficios)).fetchone()

    totais_beneficios_pendentes = conexao.execute("""
        SELECT
            COALESCE(SUM(CASE
                WHEN EXISTS (
                    SELECT 1 FROM rh_beneficios_lancamentos AS antigo
                    WHERE antigo.empresa_id = b.empresa_id
                      AND antigo.competencia = b.competencia
                      AND antigo.tipo = 'Vale-transporte'
                ) OR EXISTS (
                    SELECT 1 FROM rh_beneficios_contas_pagar AS l
                    WHERE l.empresa_id = b.empresa_id
                      AND l.colaborador_id = b.colaborador_id
                      AND l.competencia = b.competencia
                      AND l.tipo = 'Vale-transporte'
                ) THEN 0 ELSE b.vale_transporte END), 0)
                AS vale_transporte,
            COALESCE(SUM(CASE
                WHEN EXISTS (
                    SELECT 1 FROM rh_beneficios_lancamentos AS antigo
                    WHERE antigo.empresa_id = b.empresa_id
                      AND antigo.competencia = b.competencia
                      AND antigo.tipo = 'Vale-alimentação'
                ) OR EXISTS (
                    SELECT 1 FROM rh_beneficios_contas_pagar AS l
                    WHERE l.empresa_id = b.empresa_id
                      AND l.colaborador_id = b.colaborador_id
                      AND l.competencia = b.competencia
                      AND l.tipo = 'Vale-alimentação'
                ) THEN 0 ELSE b.vale_alimentacao END), 0)
                AS vale_alimentacao
        FROM rh_beneficios AS b
        WHERE b.empresa_id = ? AND b.competencia = ?
    """, (empresa_id, mes_beneficios)).fetchone()

    lancamentos_legados = conexao.execute("""
        SELECT l.tipo, l.conta_pagar_id, cp.situacao,
               cp.fornecedor, cp.data_vencimento
        FROM rh_beneficios_lancamentos AS l
        JOIN contas_pagar AS cp
          ON cp.id = l.conta_pagar_id AND cp.empresa_id = l.empresa_id
        WHERE l.empresa_id = ? AND l.competencia = ?
        ORDER BY l.tipo
    """, (empresa_id, mes_beneficios)).fetchall()
    tipos_lancados_legados = [
        lancamento["tipo"] for lancamento in lancamentos_legados
    ]

    conexao.close()

    if not session.get("csrf_rh"):
        session["csrf_rh"] = token_urlsafe(32)

    return render_template(
        "rh.html",
        colaboradores=colaboradores,
        colaboradores_ativos=colaboradores_ativos,
        registros_ponto=registros_ponto,
        beneficios=beneficios,
        mes_beneficios=mes_beneficios,
        totais_beneficios=totais_beneficios,
        totais_beneficios_pendentes=totais_beneficios_pendentes,
        lancamentos_legados=lancamentos_legados,
        tipos_lancados_legados=tipos_lancados_legados,
        comissoes=comissoes,
        comissoes_pendentes=comissoes_pendentes,
        fechamentos_comissoes=fechamentos_comissoes,
        percentual_comissao=percentual_comissao,
        base_comissao=base_comissao,
        percentual_comissao_locacao=percentual_comissao_locacao,
        mes_atual=date.today().strftime("%Y-%m"),
        csrf_token=session["csrf_rh"],
        secao=secao
    )


@app.route("/rh/colaboradores/<int:id>/editar", methods=["GET", "POST"])
def editar_colaborador(id):
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    from hmac import compare_digest

    empresa_id = session["empresa_id"]
    conexao = conectar()
    colaborador = conexao.execute("""
        SELECT * FROM colaboradores
        WHERE id = ? AND empresa_id = ?
    """, (id, empresa_id)).fetchone()

    if colaborador is None:
        conexao.close()
        return "Colaborador não encontrado.", 404

    if request.method == "POST":
        token = request.form.get("csrf_token", "")
        token_esperado = session.get("csrf_rh", "")
        if not token or not token_esperado or not compare_digest(
            token, token_esperado
        ):
            conexao.close()
            return "Solicitação não autorizada.", 403

        nome = request.form.get("nome", "").strip()
        documento = request.form.get("documento", "").strip()
        cargo = request.form.get("cargo", "").strip()
        data_admissao = request.form.get("data_admissao", "").strip()
        telefone = request.form.get("telefone", "").strip()
        tipo_contratacao = request.form.get("tipo_contratacao", "").strip().upper()
        situacao = request.form.get("situacao", "").strip()
        try:
            remuneracao_mensal = Decimal(
                request.form.get("remuneracao_mensal", "").strip().replace(",", ".")
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except (InvalidOperation, TypeError, ValueError):
            conexao.close()
            return "Informe uma remuneração mensal válida.", 400

        if not nome or not cargo:
            conexao.close()
            return "Informe o nome e o cargo do colaborador.", 400
        if tipo_contratacao not in ("CLT", "PJ"):
            conexao.close()
            return "Selecione se o colaborador é CLT ou PJ.", 400
        if situacao not in ("Ativo", "Inativo"):
            conexao.close()
            return "Selecione uma situação válida para o colaborador.", 400
        if not remuneracao_mensal.is_finite() or remuneracao_mensal < 0:
            conexao.close()
            return "A remuneração mensal deve ser um valor válido e não negativo.", 400
        if data_admissao:
            try:
                date.fromisoformat(data_admissao)
            except ValueError:
                conexao.close()
                return "Informe uma data de admissão válida.", 400

        conexao.execute("""
            UPDATE colaboradores
            SET nome = ?, documento = ?, cargo = ?, data_admissao = ?,
                telefone = ?, tipo_contratacao = ?, remuneracao_mensal = ?,
                comissionado = ?, comissionado_locacao = ?, situacao = ?
            WHERE id = ? AND empresa_id = ?
        """, (
            nome, documento or None, cargo, data_admissao or None,
            telefone or None, tipo_contratacao, float(remuneracao_mensal),
            1 if request.form.get("comissionado") == "1" else 0,
            1 if request.form.get("comissionado_locacao") == "1" else 0,
            situacao, id, empresa_id
        ))
        conexao.commit()
        conexao.close()
        return redirect(url_for("recursos_humanos", secao="colaboradores"))

    conexao.close()
    return render_template(
        "editar_colaborador.html",
        colaborador=colaborador,
        csrf_token=session.get("csrf_rh", "")
    )


@app.route("/")
def inicio():

    empresa_id = session.get("empresa_id")
    conexao = conectar()
    produtos_estoque_baixo = conexao.execute("""
        SELECT codigo, nome, quantidade_estoque, estoque_minimo
        FROM produtos
        WHERE empresa_id = ?
        AND quantidade_estoque <= estoque_minimo
        ORDER BY quantidade_estoque ASC
    """, (empresa_id,)).fetchall()

    mes_atual = __import__('datetime').date.today().strftime('%Y-%m')

    total_recebido = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_receber
        WHERE empresa_id = ?
        AND situacao = 'Recebida'
        AND data_recebimento LIKE ?
    """, (empresa_id, mes_atual + '%')).fetchone()[0]

    total_pago = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_pagar
        WHERE empresa_id = ?
        AND situacao = 'Paga'
        AND data_pagamento LIKE ?
    """, (empresa_id, mes_atual + '%')).fetchone()[0]

    total_a_receber = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_receber
        WHERE empresa_id = ?
        AND situacao = 'Pendente'
    """, (empresa_id,)).fetchone()[0]

    total_a_pagar = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_pagar
        WHERE empresa_id = ?
        AND situacao = 'Pendente'
    """, (empresa_id,)).fetchone()[0]


    meses_financeiros = []

    hoje = date.today()

    for deslocamento in range(5, -1, -1):

        numero_mes = hoje.year * 12 + hoje.month - 1 - deslocamento

        ano = numero_mes // 12
        mes = numero_mes % 12 + 1

        mes_referencia = f"{ano:04d}-{mes:02d}"

        entradas = conexao.execute("""
            SELECT COALESCE(SUM(valor), 0)
            FROM contas_receber
            WHERE empresa_id = ?
            AND situacao = 'Recebida'
            AND data_recebimento LIKE ?
        """, (empresa_id, mes_referencia + '%')).fetchone()[0]

        saidas = conexao.execute("""
            SELECT COALESCE(SUM(valor), 0)
            FROM contas_pagar
            WHERE empresa_id = ?
            AND situacao = 'Paga'
            AND data_pagamento LIKE ?
        """, (empresa_id, mes_referencia + '%')).fetchone()[0]

        meses_financeiros.append({
            "mes": f"{mes:02d}/{str(ano)[-2:]}",
            "entradas": entradas,
            "saidas": saidas,
            "resultado": entradas - saidas
        })

    maior_movimento = max(
        [max(m["entradas"], m["saidas"]) for m in meses_financeiros] or [0]
    )
    maior_resultado = max(
        [abs(m["resultado"]) for m in meses_financeiros] or [0]
    )

    saldo_caixa = total_recebido - total_pago
    conexao.close()

    return render_template("inicio.html",
        saldo_caixa=saldo_caixa,
        total_recebido=total_recebido,
        total_pago=total_pago,
        total_a_receber=total_a_receber,
        total_a_pagar=total_a_pagar,
        meses_financeiros=meses_financeiros,
        maior_movimento=maior_movimento,
        maior_resultado=maior_resultado,
        produtos_estoque_baixo=produtos_estoque_baixo
    )


@app.route("/api/dashboard-vendas")
def api_dashboard_vendas():
    if session.get("perfil") not in ("Proprietario", "Financeiro", "Comercial"):
        return jsonify(erro="Acesso não permitido."), 403

    mes_selecionado = request.args.get("mes", date.today().strftime("%Y-%m"))
    try:
        referencia = datetime.strptime(mes_selecionado, "%Y-%m").date()
    except ValueError:
        return jsonify(erro="Mês inválido."), 400

    empresa_id = session.get("empresa_id")
    if not empresa_id:
        return jsonify(erro="Sessão inválida."), 401

    conexao = conectar()
    try:
        vendas_diarias = conexao.execute("""
            SELECT CAST(substr(data_venda, 9, 2) AS INTEGER) AS dia,
                   COUNT(*) AS quantidade,
                   COALESCE(SUM(valor_total), 0) AS valor
            FROM vendas
            WHERE empresa_id = ?
              AND substr(data_venda, 1, 7) = ?
            GROUP BY substr(data_venda, 9, 2)
            ORDER BY dia
        """, (empresa_id, mes_selecionado)).fetchall()

        locacoes_diarias = conexao.execute("""
            SELECT CAST(substr(data_retirada, 9, 2) AS INTEGER) AS dia,
                   COUNT(*) AS quantidade,
                   COALESCE(SUM(valor), 0) AS valor
            FROM locacoes
            WHERE empresa_id = ?
              AND substr(data_retirada, 1, 7) = ?
            GROUP BY substr(data_retirada, 9, 2)
            ORDER BY dia
        """, (empresa_id, mes_selecionado)).fetchall()

        recebido_locacoes = conexao.execute("""
            SELECT COALESCE(SUM(valor), 0)
            FROM contas_receber
            WHERE empresa_id = ?
              AND locacao_id IS NOT NULL
              AND situacao = 'Recebida'
              AND substr(data_recebimento, 1, 7) = ?
        """, (empresa_id, mes_selecionado)).fetchone()[0]
    finally:
        conexao.close()

    vendas_por_dia = {
        int(linha["dia"]): {
            "quantidade": int(linha["quantidade"]),
            "valor": float(linha["valor"] or 0)
        }
        for linha in vendas_diarias
    }
    locacoes_por_dia = {
        int(linha["dia"]): {
            "quantidade": int(linha["quantidade"]),
            "valor": float(linha["valor"] or 0)
        }
        for linha in locacoes_diarias
    }
    quantidade_dias = __import__("calendar").monthrange(referencia.year, referencia.month)[1]
    dias = [
        {
            "dia": dia,
            "quantidade_vendas": vendas_por_dia.get(dia, {}).get("quantidade", 0),
            "vendas": vendas_por_dia.get(dia, {}).get("valor", 0),
            "quantidade_locacoes": locacoes_por_dia.get(dia, {}).get("quantidade", 0),
            "locacoes": locacoes_por_dia.get(dia, {}).get("valor", 0)
        }
        for dia in range(1, quantidade_dias + 1)
    ]
    total_vendas = sum(item["vendas"] for item in dias)
    quantidade_vendas = sum(item["quantidade_vendas"] for item in dias)
    total_locacoes = sum(item["locacoes"] for item in dias)
    quantidade_locacoes = sum(item["quantidade_locacoes"] for item in dias)

    return jsonify(
        mes=mes_selecionado,
        total_vendas=float(total_vendas),
        quantidade_vendas=quantidade_vendas,
        ticket_medio=(float(total_vendas / quantidade_vendas) if quantidade_vendas else 0),
        total_locacoes=float(total_locacoes),
        quantidade_locacoes=quantidade_locacoes,
        total_comercializado=float(total_vendas + total_locacoes),
        recebido_locacoes=float(recebido_locacoes or 0),
        dias=dias
    )


SITUACOES_CALIBRACAO = (
    "Recebido",
    "Em calibração",
    "Aguardando aprovação",
    "Concluída",
    "Entregue",
    "Cancelada"
)
RESULTADOS_CALIBRACAO = (
    "Pendente",
    "Aprovado",
    "Reprovado",
    "Ajuste necessário"
)


def _dados_formulario_calibracao(form):
    dados = {
        "cliente_id": form.get("cliente_id", "").strip(),
        "nome_equipamento": form.get("nome_equipamento", "").strip(),
        "marca": form.get("marca", "").strip(),
        "modelo": form.get("modelo", "").strip(),
        "numero_serie": form.get("numero_serie", "").strip(),
        "tipo_gas": form.get("tipo_gas", "").strip(),
        "data_entrada": form.get("data_entrada", "").strip(),
        "tecnico_responsavel": form.get("tecnico_responsavel", "").strip(),
        "situacao": form.get("situacao", "Recebido").strip(),
        "resultado": form.get("resultado", "Pendente").strip(),
        "data_conclusao": form.get("data_conclusao", "").strip(),
        "proxima_calibracao": form.get("proxima_calibracao", "").strip(),
        "numero_certificado": form.get("numero_certificado", "").strip(),
        "observacoes": form.get("observacoes", "").strip()
    }

    try:
        dados["cliente_id"] = int(dados["cliente_id"])
    except (TypeError, ValueError):
        return None, "Selecione um cliente válido."

    if not dados["nome_equipamento"] or not dados["numero_serie"]:
        return None, "Informe o equipamento e o número de série."
    if dados["situacao"] not in SITUACOES_CALIBRACAO:
        return None, "Selecione uma situação válida para a calibração."
    if dados["resultado"] not in RESULTADOS_CALIBRACAO:
        return None, "Selecione um resultado válido para a calibração."

    datas = {}
    for campo in ("data_entrada", "data_conclusao", "proxima_calibracao"):
        valor = dados[campo]
        if campo == "data_entrada" and not valor:
            return None, "Informe a data de entrada do equipamento."
        if valor:
            try:
                datas[campo] = date.fromisoformat(valor)
            except ValueError:
                return None, "Verifique as datas informadas."

    if "data_conclusao" in datas and datas["data_conclusao"] < datas["data_entrada"]:
        return None, "A conclusão não pode ser anterior à entrada."
    data_referencia = datas.get("data_conclusao", datas["data_entrada"])
    if "proxima_calibracao" in datas and datas["proxima_calibracao"] < data_referencia:
        return None, "A próxima calibração deve ser posterior à conclusão."
    if dados["situacao"] in ("Concluída", "Entregue"):
        if not dados["data_conclusao"] or dados["resultado"] == "Pendente":
            return None, "Informe a data de conclusão e o resultado antes de concluir o serviço."

    return dados, None


def _renderizar_calibracoes(erro=None, editar=None):
    empresa_id = session["empresa_id"]
    conexao = conectar()
    try:
        clientes = conexao.execute("""
            SELECT id, nome
            FROM clientes
            WHERE empresa_id = ?
            ORDER BY nome
        """, (empresa_id,)).fetchall()

        registros = conexao.execute("""
            SELECT ca.*, cl.nome AS cliente_nome
            FROM calibracoes ca
            JOIN clientes cl
              ON cl.id = ca.cliente_id
             AND cl.empresa_id = ca.empresa_id
            WHERE ca.empresa_id = ?
            ORDER BY ca.data_entrada DESC, ca.id DESC
        """, (empresa_id,)).fetchall()
    finally:
        conexao.close()

    return render_template(
        "calibracoes.html",
        clientes=clientes,
        registros=registros,
        erro=erro,
        editar=editar,
        hoje=date.today().isoformat(),
        situacoes_calibracao=SITUACOES_CALIBRACAO,
        resultados_calibracao=RESULTADOS_CALIBRACAO
    )


@app.route("/calibracoes", methods=["GET", "POST"])
def calibracoes():
    empresa_id = session["empresa_id"]
    if request.method == "POST":
        dados, erro = _dados_formulario_calibracao(request.form)
        if erro:
            return _renderizar_calibracoes(erro=erro), 400

        conexao = conectar()
        try:
            cliente = conexao.execute(
                "SELECT id FROM clientes WHERE id = ? AND empresa_id = ?",
                (dados["cliente_id"], empresa_id)
            ).fetchone()
            if cliente is None:
                return _renderizar_calibracoes(erro="O cliente selecionado não foi encontrado."), 400

            conexao.execute("""
                INSERT INTO calibracoes (
                    empresa_id, cliente_id, nome_equipamento, marca, modelo,
                    numero_serie, tipo_gas, data_entrada, tecnico_responsavel,
                    situacao, resultado, data_conclusao, proxima_calibracao,
                    numero_certificado, observacoes
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
            """, (
                empresa_id, dados["cliente_id"], dados["nome_equipamento"],
                dados["marca"], dados["modelo"], dados["numero_serie"],
                dados["tipo_gas"], dados["data_entrada"],
                dados["tecnico_responsavel"], dados["situacao"],
                dados["resultado"], dados["data_conclusao"] or None,
                dados["proxima_calibracao"] or None,
                dados["numero_certificado"], dados["observacoes"]
            ))
            conexao.commit()
        finally:
            conexao.close()
        return redirect(url_for("calibracoes"))

    return _renderizar_calibracoes()


@app.route("/calibracoes/editar/<int:calibracao_id>", methods=["GET", "POST"])
def editar_calibracao(calibracao_id):
    empresa_id = session["empresa_id"]
    conexao = conectar()
    calibracao = conexao.execute("""
        SELECT * FROM calibracoes
        WHERE id = ? AND empresa_id = ?
    """, (calibracao_id, empresa_id)).fetchone()
    conexao.close()
    if calibracao is None:
        return "Registro de calibração não encontrado.", 404

    if request.method == "POST":
        dados, erro = _dados_formulario_calibracao(request.form)
        if erro:
            return _renderizar_calibracoes(erro=erro, editar=calibracao), 400

        conexao = conectar()
        try:
            cliente = conexao.execute(
                "SELECT id FROM clientes WHERE id = ? AND empresa_id = ?",
                (dados["cliente_id"], empresa_id)
            ).fetchone()
            if cliente is None:
                return _renderizar_calibracoes(
                    erro="O cliente selecionado não foi encontrado.", editar=calibracao
                ), 400

            conexao.execute("""
                UPDATE calibracoes
                SET cliente_id = ?, nome_equipamento = ?, marca = ?, modelo = ?,
                    numero_serie = ?, tipo_gas = ?, data_entrada = ?,
                    tecnico_responsavel = ?, situacao = ?, resultado = ?,
                    data_conclusao = ?, proxima_calibracao = ?,
                    numero_certificado = ?, observacoes = ?
                WHERE id = ? AND empresa_id = ?
            """, (
                dados["cliente_id"], dados["nome_equipamento"], dados["marca"],
                dados["modelo"], dados["numero_serie"], dados["tipo_gas"],
                dados["data_entrada"], dados["tecnico_responsavel"],
                dados["situacao"], dados["resultado"],
                dados["data_conclusao"] or None,
                dados["proxima_calibracao"] or None,
                dados["numero_certificado"], dados["observacoes"],
                calibracao_id, empresa_id
            ))
            conexao.commit()
        finally:
            conexao.close()
        return redirect(url_for("calibracoes"))

    return _renderizar_calibracoes(editar=calibracao)


@app.route("/calibracoes/imprimir/<int:calibracao_id>")
def imprimir_calibracao(calibracao_id):
    conexao = conectar()
    try:
        calibracao = conexao.execute("""
            SELECT ca.*, cl.nome AS cliente_nome,
                   cl.documento AS cliente_documento,
                   cl.telefone AS cliente_telefone
            FROM calibracoes ca
            JOIN clientes cl
              ON cl.id = ca.cliente_id
             AND cl.empresa_id = ca.empresa_id
            WHERE ca.id = ? AND ca.empresa_id = ?
        """, (calibracao_id, session["empresa_id"])).fetchone()
    finally:
        conexao.close()

    if calibracao is None:
        return "Registro de calibração não encontrado.", 404
    return render_template("imprimir_calibracao.html", calibracao=calibracao)


@app.route("/locacoes", methods=["GET", "POST"])
def locacoes():
    empresa_id = session["empresa_id"]
    conexao = conectar()
    cursor = conexao.cursor()

    if request.method == "POST":
        from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

        try:
            cliente_id = int(request.form.get("cliente_id", ""))
            equipamento_id = int(request.form.get("equipamento_id", ""))
            valor_decimal = Decimal(request.form.get("valor", "").replace(",", "."))
            data_retirada = date.fromisoformat(request.form.get("data_retirada", ""))
            data_prevista = date.fromisoformat(request.form.get("data_prevista", ""))
        except (TypeError, ValueError, InvalidOperation):
            conexao.close()
            return "Confira cliente, equipamento, datas e valor da locação.", 400

        if (
            cliente_id <= 0 or equipamento_id <= 0
            or not valor_decimal.is_finite() or valor_decimal < 0
            or data_prevista < data_retirada
        ):
            conexao.close()
            return "Informe dados válidos para a locação.", 400

        modalidade = request.form["modalidade"]
        data_retirada_texto = data_retirada.isoformat()
        data_prevista_texto = data_prevista.isoformat()
        valor = valor_decimal.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        observacoes = request.form["observacoes"]
                        # Inicia uma transação protegida no SQLite
        import sqlite3

        try:
            cursor.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as erro:
            conexao.close()

            if "locked" in str(erro).lower() or "busy" in str(erro).lower():
                return "O sistema está ocupado. Tente novamente em alguns instantes.", 503

            raise

        colaboradores_locacao = cursor.execute("""
            SELECT id
            FROM colaboradores
            WHERE empresa_id = ? AND situacao = 'Ativo'
              AND comissionado_locacao = 1
            ORDER BY id
        """, (empresa_id,)).fetchall()

        percentual_locacao = None
        if colaboradores_locacao:
            configuracao_locacao = cursor.execute("""
                SELECT percentual_comissao_locacao
                FROM rh_configuracoes
                WHERE empresa_id = ?
            """, (empresa_id,)).fetchone()
            if (
                configuracao_locacao is None
                or configuracao_locacao["percentual_comissao_locacao"] is None
            ):
                conexao.rollback()
                conexao.close()
                return "Configure o percentual de comissão de locação no RH.", 400
            percentual_locacao = Decimal(
                str(configuracao_locacao["percentual_comissao_locacao"])
            )
            if (
                not percentual_locacao.is_finite()
                or percentual_locacao < 0
                or percentual_locacao > 100
            ):
                conexao.rollback()
                conexao.close()
                return "O percentual de comissão de locação está inválido.", 400

        # Verifica se o equipamento está disponível
        equipamento = cursor.execute("""
            SELECT id, situacao
            FROM equipamentos
            WHERE id = ? AND empresa_id = ?
        """, (equipamento_id, empresa_id)).fetchone()

        # Verifica se já existe uma locação ativa
        locacao_ativa = cursor.execute("""
            SELECT id
            FROM locacoes
            WHERE empresa_id = ?
              AND equipamento_id = ?
              AND situacao = 'Ativa'
            LIMIT 1
        """, (empresa_id, equipamento_id)).fetchone()

        if (
            equipamento is None
            or equipamento["situacao"] != "Disponível"
            or locacao_ativa is not None
        ):
            conexao.rollback()
            conexao.close()
            return "Este equipamento não está disponível para locação.", 409

        cliente = cursor.execute("""
            SELECT id FROM clientes
            WHERE id = ? AND empresa_id = ?
        """, (cliente_id, empresa_id)).fetchone()
        if cliente is None:
            conexao.rollback()
            conexao.close()
            return "Cliente não encontrado.", 404

        cursor.execute("""
            INSERT INTO locacoes (
                empresa_id, cliente_id, equipamento_id,
                   modalidade, data_retirada,
                data_prevista_devolucao, valor,
                situacao, observacoes
            )
                 VALUES (?, ?, ?, ?, ?, ?, ?, 'Ativa', ?)
        """, (
            empresa_id, cliente_id, equipamento_id,
            modalidade, data_retirada_texto,
            data_prevista_texto, float(valor), observacoes
        ))
        # Identifica a locação que acabou de ser cadastrada
        locacao_id = cursor.lastrowid

        cursor.execute("""
            UPDATE equipamentos
            SET situacao = 'Alugado'
            WHERE id = ?
              AND empresa_id = ?
              AND situacao = 'Disponível'
        """, (equipamento_id, empresa_id))

        # Confirma que o equipamento foi reservado
        if cursor.rowcount != 1:
            conexao.rollback()
            conexao.close()
            return "Este equipamento não está disponível para locação.", 409

        if percentual_locacao is not None:
            valor_comissao_locacao = (
                valor * percentual_locacao / Decimal("100")
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            for colaborador in colaboradores_locacao:
                cursor.execute("""
                    INSERT INTO rh_comissoes_itens (
                        empresa_id, colaborador_id, origem, locacao_id,
                        competencia, percentual, valor
                    )
                    VALUES (?, ?, 'locacoes_empresa', ?, ?, ?, ?)
                """, (
                    empresa_id, colaborador["id"], locacao_id,
                    data_retirada_texto[:7], float(percentual_locacao),
                    float(valor_comissao_locacao)
                ))
        # Cria a cobrança vinculada à locação
        cursor.execute("""
            INSERT INTO contas_receber (
                empresa_id,
                cliente_id,
                locacao_id,
                descricao,
                valor,
                data_emissao,
                data_vencimento,
                situacao,
                observacoes
            )
            SELECT ?, ?, ?, ?, ?, ?, ?, 'Pendente', ?
            WHERE NOT EXISTS (
                SELECT 1
                FROM contas_receber
                WHERE empresa_id = ?
                  AND locacao_id = ?
            )
        """, (
            empresa_id,
            cliente_id,
            locacao_id,
            f"Locação de equipamento - {modalidade}",
            valor,
            date.today().isoformat(),
            data_prevista_texto,
            observacoes,
            empresa_id,
            locacao_id
        ))


        conexao.commit()
        conexao.close()
        return redirect(url_for("locacoes"))

    clientes = cursor.execute(
        "SELECT * FROM clientes WHERE empresa_id = ? ORDER BY nome",
        (empresa_id,)
    ).fetchall()

    equipamentos = cursor.execute("""
        SELECT * FROM equipamentos
        WHERE empresa_id = ? AND situacao = 'Disponível'
        ORDER BY nome
    """, (empresa_id,)).fetchall()

    registros = cursor.execute("""
        SELECT locacoes.*, clientes.nome AS cliente_nome,
               equipamentos.nome AS equipamento_nome
        FROM locacoes
        JOIN clientes ON clientes.id = locacoes.cliente_id
        JOIN equipamentos ON equipamentos.id = locacoes.equipamento_id
        WHERE locacoes.empresa_id = ?
        ORDER BY locacoes.id DESC
    """, (empresa_id,)).fetchall()


    conexao.close()

    # Data atual para identificar locações atrasadas
    from datetime import date
    hoje = date.today().isoformat()

    return render_template(
        "locacoes.html",
        clientes=clientes,
        equipamentos=equipamentos,
        registros=registros,
        hoje=hoje
    )



# ==========================================
# DEVOLUÇÃO DE EQUIPAMENTOS LOCADOS
# ==========================================

@app.route("/locacoes/devolver/<int:locacao_id>", methods=["POST"])
def devolver_locacao(locacao_id):

    empresa_id = session["empresa_id"]
    conexao = conectar()

    try:
        locacao = conexao.execute("""
            SELECT equipamento_id, situacao
            FROM locacoes
            WHERE id = ? AND empresa_id = ?
        """, (locacao_id, empresa_id)).fetchone()

        if locacao is None or locacao["situacao"] != "Ativa":
            return redirect(url_for("locacoes"))

        # Finaliza a locação e registra a devolução
        conexao.execute("""
            UPDATE locacoes
            SET situacao = 'Finalizada',
                data_devolucao = ?
            WHERE id = ?
              AND empresa_id = ?
              AND situacao = 'Ativa'
        """, (date.today().isoformat(), locacao_id, empresa_id))

        # Libera o equipamento para outra locação
        conexao.execute("""
            UPDATE equipamentos
            SET situacao = 'Disponível'
            WHERE id = ?
              AND empresa_id = ?
              AND situacao = 'Alugado'
        """, (locacao["equipamento_id"], empresa_id))

        conexao.commit()

    finally:
        conexao.close()

    return redirect(url_for("locacoes"))

# ==========================================
# CONTAS A RECEBER
# ==========================================

@app.route("/contas-receber", methods=["GET", "POST"])
def contas_receber():

    conexao = conectar()

    if request.method == "POST":

        cliente_id = request.form["cliente_id"]
        descricao = request.form["descricao"]
        valor = float(request.form["valor"])
        data_vencimento = request.form["data_vencimento"]
        observacoes = request.form["observacoes"]

        conexao.execute("""
            INSERT INTO contas_receber (
                empresa_id,
                cliente_id,
                descricao,
                valor,
                data_vencimento,
                situacao,
                observacoes
            )
            VALUES (?, ?, ?, ?, ?, 'Pendente', ?)
        """, (
            1,
            cliente_id,
            descricao,
            valor,
            data_vencimento,
            observacoes
        ))

        conexao.commit()
        conexao.close()

        return redirect(url_for("contas_receber"))

    clientes = conexao.execute("""
        SELECT * FROM clientes
        WHERE empresa_id = 1
        ORDER BY nome
    """).fetchall()

    registros = conexao.execute("""
        SELECT contas_receber.*,
               clientes.nome AS cliente_nome
        FROM contas_receber
        JOIN clientes
            ON clientes.id = contas_receber.cliente_id
        WHERE contas_receber.empresa_id = 1
        ORDER BY contas_receber.data_vencimento
    """).fetchall()

    conexao.close()


    return render_template("contas_receber.html", clientes=clientes, registros=registros)


# ==========================================
# CONTAS A PAGAR
# ==========================================

@app.route("/contas-pagar", methods=["GET", "POST"])
def contas_pagar():

    empresa_id = session["empresa_id"]
    conexao = conectar()

    if request.method == "POST":

        descricao = request.form["descricao"]
        categoria = request.form["categoria"]
        fornecedor = request.form["fornecedor"]
        valor = float(request.form["valor"])
        data_vencimento = request.form["data_vencimento"]
        observacoes = request.form["observacoes"]

        conexao.execute("""
            INSERT INTO contas_pagar (
                empresa_id,
                descricao,
                categoria,
                fornecedor,
                valor,
                data_vencimento,
                situacao,
                observacoes
            )
            VALUES (?, ?, ?, ?, ?, ?, 'Pendente', ?)
        """, (
            empresa_id,
            descricao,
            categoria,
            fornecedor,
            valor,
            data_vencimento,
            observacoes
        ))

        conexao.commit()
        conexao.close()

        return redirect(url_for("contas_pagar"))

    registros = conexao.execute("""
        SELECT * FROM contas_pagar
        WHERE empresa_id = ?
        ORDER BY data_vencimento
    """, (empresa_id,)).fetchall()

    conexao.close()


    return render_template("contas_pagar.html", registros=registros)

# ==========================================
# REGISTRAR PAGAMENTO
# ==========================================

@app.route("/contas-pagar/pagar/<int:id>", methods=["POST"])
def pagar_conta(id):

    empresa_id = session["empresa_id"]
    conexao = conectar()
    try:
        conexao.execute("BEGIN IMMEDIATE")
        pagamento = conexao.execute("""
            UPDATE contas_pagar
            SET situacao = 'Paga',
                data_pagamento = date('now', 'localtime')
            WHERE id = ? AND empresa_id = ?
        """, (id, empresa_id))

        if pagamento.rowcount:
            conexao.execute("""
                UPDATE rh_comissoes_fechamentos
                SET situacao = 'Paga'
                WHERE empresa_id = ? AND conta_pagar_id = ?
            """, (empresa_id, id))
            conexao.execute("""
                UPDATE comissoes
                SET situacao = 'Paga'
                WHERE empresa_id = ? AND conta_pagar_id = ?
            """, (empresa_id, id))
            conexao.execute("""
                UPDATE rh_comissoes_itens
                SET situacao = 'Paga'
                WHERE empresa_id = ? AND conta_pagar_id = ?
            """, (empresa_id, id))

        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()

    return redirect(url_for("contas_pagar"))
# ==========================================
# REGISTRAR RECEBIMENTO
# ==========================================

@app.route("/contas-receber/receber/<int:id>", methods=["POST"])
def receber_conta(id):

    conexao = conectar()

    conexao.execute("""
        UPDATE contas_receber
        SET situacao = 'Recebida',
            data_recebimento = date('now', 'localtime')
        WHERE id = ? AND empresa_id = 1
    """, (id,))

    conexao.commit()
    conexao.close()

    return redirect(url_for("contas_receber"))


@app.route("/fechamento-mensal")
def fechamento_mensal():

    conexao = conectar()

    mes_atual = request.args.get('mes') or __import__('datetime').date.today().strftime('%Y-%m')

    total_recebido = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_receber
        WHERE empresa_id = 1
        AND situacao = 'Recebida'
        AND data_recebimento LIKE ?
    """, (mes_atual + '%',)).fetchone()[0]

    total_pago = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_pagar
        WHERE empresa_id = 1
        AND situacao = 'Paga'
        AND data_pagamento LIKE ?
    """, (mes_atual + '%',)).fetchone()[0]

    total_a_receber = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_receber
        WHERE empresa_id = 1
        AND situacao = 'Pendente'
    """).fetchone()[0]

    total_a_pagar = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_pagar
        WHERE empresa_id = 1
        AND situacao = 'Pendente'
    """).fetchone()[0]

    resultado = total_recebido - total_pago

    conexao.close()

    return render_template("fechamento_mensal.html",
    total_recebido=total_recebido,
    total_pago=total_pago,
    resultado=resultado,
    total_a_receber=total_a_receber,
    total_a_pagar=total_a_pagar,
    mes_atual=mes_atual
    )

@app.route("/fechamento-anual")
def fechamento_anual():

    conexao = conectar()

    ano_atual = request.args.get('ano') or str(__import__('datetime').date.today().year)

    dados_mensais = conexao.execute("""
        SELECT
            substr(data_recebimento, 6, 2) AS mes,
            SUM(valor) AS total
        FROM contas_receber
        WHERE empresa_id = 1
        AND situacao = 'Recebida'
        AND data_recebimento LIKE ?
        GROUP BY substr(data_recebimento, 6, 2)
    """, (ano_atual + '%',)).fetchall()

    dados_pagamentos = conexao.execute("""
        SELECT
            substr(data_pagamento, 6, 2) AS mes,
            SUM(valor) AS total
        FROM contas_pagar
        WHERE empresa_id = 1
        AND situacao = 'Paga'
        AND data_pagamento LIKE ?
        GROUP BY substr(data_pagamento, 6, 2)
    """, (ano_atual + '%',)).fetchall()

    recebimentos = {int(item['mes']): item['total'] for item in dados_mensais}
    pagamentos = {int(item['mes']): item['total'] for item in dados_pagamentos}

    nomes_meses = [
        'Janeiro', 'Fevereiro', 'Março', 'Abril',
        'Maio', 'Junho', 'Julho', 'Agosto',
        'Setembro', 'Outubro', 'Novembro', 'Dezembro'
    ]

    meses = []

    for numero in range(1, 13):
        recebido = recebimentos.get(numero, 0) or 0
        pago = pagamentos.get(numero, 0) or 0

        meses.append({
            'nome': nomes_meses[numero - 1],
            'recebido': recebido,
            'pago': pago,
            'resultado': recebido - pago
        })

    total_recebido = sum(item['recebido'] for item in meses)
    total_pago = sum(item['pago'] for item in meses)
    resultado_anual = total_recebido - total_pago

    total_a_receber = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_receber
        WHERE empresa_id = 1
        AND situacao = 'Pendente'
    """).fetchone()[0]

    total_a_pagar = conexao.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM contas_pagar
        WHERE empresa_id = 1
        AND situacao = 'Pendente'
    """).fetchone()[0]

    conexao.close()

    return render_template("fechamento_anual.html",
    ano_atual=ano_atual,
    total_recebido=total_recebido,
    total_pago=total_pago,
    resultado_anual=resultado_anual,
    total_a_receber=total_a_receber,
    total_a_pagar=total_a_pagar,
    meses=meses
    )

@app.route("/fluxo-caixa")

def fluxo_caixa():
    hoje = date.today()
    mes_selecionado = request.args.get(
        'mes', hoje.strftime('%Y-%m')
    )

    # Validar o mês selecionado
    try:
        ano, mes = mes_selecionado.split('-')
        ano = int(ano)
        mes = int(mes)

        if mes < 1 or mes > 12 or ano < 1900 or ano > 9999:
            raise ValueError

        mes_selecionado = f"{ano:04d}-{mes:02d}"

    except (ValueError, TypeError):
        ano = hoje.year
        mes = hoje.month
        mes_selecionado = hoje.strftime('%Y-%m')

    data_inicio = f"{ano:04d}-{mes:02d}-01"

    if mes == 12:
        data_fim = f"{ano + 1:04d}-01-01"
    else:
        data_fim = f"{ano:04d}-{mes + 1:02d}-01"

    conexao = conectar()

    recebimentos = conexao.execute("""
        SELECT descricao, valor,
               data_recebimento AS data,
               'Entrada' AS tipo
        FROM contas_receber
        WHERE empresa_id = 1
        AND situacao = 'Recebida'
        AND data_recebimento >= ?
        AND data_recebimento < ?
    """, (data_inicio, data_fim)).fetchall()

    pagamentos = conexao.execute("""
        SELECT descricao, valor,
               data_pagamento AS data,
               'Saída' AS tipo
        FROM contas_pagar
        WHERE empresa_id = 1
        AND situacao = 'Paga'
        AND data_pagamento >= ?
        AND data_pagamento < ?
    """, (data_inicio, data_fim)).fetchall()

    movimentacoes = list(recebimentos) + list(pagamentos)

    movimentacoes.sort(
        key=lambda item: item['data'] or '',
        reverse=True
    )

    total_entradas = sum(
        item['valor'] for item in recebimentos
    )

    total_saidas = sum(
        item['valor'] for item in pagamentos
    )

    saldo = total_entradas - total_saidas

    conexao.close()

    return render_template("fluxo_caixa.html",
    total_entradas=total_entradas,
    total_saidas=total_saidas,
    saldo=saldo,
    movimentacoes=movimentacoes,
    mes_selecionado=mes_selecionado
    )



# ==========================================
# LOGIN DO SGF INDUSTRIAL
# ==========================================

@app.route("/login", methods=["GET", "POST"])
def login():
    erro = None

    if request.method == "POST":
        email = request.form.get("email", "").strip()
        senha = request.form.get("senha", "")

        conexao = conectar()
        try:
            usuario = conexao.execute("""
                SELECT id, empresa_id, nome, perfil, senha_hash
                FROM usuarios
                WHERE empresa_id = 1
                  AND email = ? COLLATE NOCASE
                  AND ativo = 1
            """, (email,)).fetchone()
        finally:
            conexao.close()

        if usuario and check_password_hash(usuario["senha_hash"], senha):
            session.clear()
            session["usuario_id"] = usuario["id"]
            session["empresa_id"] = usuario["empresa_id"]
            session["perfil"] = usuario["perfil"]
            session["nome"] = usuario["nome"]
            
            
            # Logistica entra diretamente no estoque
            if usuario["perfil"] == "Logistica":
                return redirect(url_for("produtos"))

            # Comercial entra diretamente em Vendas
            if usuario["perfil"] == "Comercial":
                return redirect(url_for("vendas"))

            # Proprietario e Financeiro entram no painel principal
            return redirect(url_for("inicio"))



        erro = "Email ou senha incorretos."

    return render_template_string("""
        <!DOCTYPE html>
        <html lang="pt-BR">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>Login | SGF Industrial</title>
            <style>
                * { box-sizing: border-box; }
                body {
                    margin: 0;
                    min-height: 100vh;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    

background: #F1F4F9 url("/static/sgf_fundo_corporativo_limpo.png") center center / cover no-repeat fixed;


                    font-family: Arial, sans-serif;
                }
                
.card {
    width: 90%;
    max-width: 480px;
    padding: 35px;
background: transparent;
backdrop-filter: none;
-webkit-backdrop-filter: none;
border: none;
box-shadow: none;
   
    box-shadow: 0 12px 35px rgba(10, 40, 75, 0.18);
}


h1 {
    background: #E5EDF7;
    border-left: 6px solid #17365D;
    color: #17365D;
    padding: 20px 22px;
    border-radius: 8px;
    font-size: 26px;
    margin: 0 0 18px;
}

                p { color: #718096; }
                label {
                    display: block;
                    margin: 18px 0 7px;
                    color: #34465D;
                    font-weight: bold;
                }
                input {
                    width: 100%;
                    padding: 12px;
                    border: 1px solid #D5DFEA;
                    border-radius: 7px;
                    font-size: 14px;
                }
                button {
                    width: 100%;
                    margin-top: 24px;
                    padding: 13px;
                    background: #17365D;
                    color: white;
                    border: none;
                    border-radius: 7px;
                    font-weight: bold;
                    cursor: pointer;
                }
                .erro { color: #B42318; }
            </style>
        </head>
        <body>
            <div class="card">
                


<div style="
    text-align: center;
    margin-bottom: 20px;
    padding: 18px 10px;
    border-radius: 25px;
   
background: radial-gradient(
    ellipse at center,
    rgba(255, 255, 255, 1) 0%,
    rgba(255, 255, 255, 1) 40%,
    rgba(255, 255, 255, 0.98) 60%,
    rgba(255, 255, 255, 0.70) 80%,
    rgba(255, 255, 255, 0) 100%
);

border-radius: 18px;
">

    <img
        src="/static/sgf_logo_corporativo_transparente.png"
        alt="SGF - Gestão Financeira Empresarial"
        style="
            display: block;
            width: 100%;
            max-width: 350px;
            height: auto;
            margin: 0 auto;
        "
    >
</div>


                <p>Acesse sua conta para continuar.</p>

                {% if erro %}
                    <p class="erro">{{ erro }}</p>
                {% endif %}

                <form method="POST">
                 
<div style="
    display: flex;
    align-items: center;
    gap: 12px;
    height: 50px;
    margin: 18px 0 12px;
    padding: 0 15px;
    background: rgba(255, 255, 255, 0.95);
    border: 1px solid #D5DFEA;
    border-radius: 10px;
">
    <svg width="22" height="22"
         viewBox="0 0 24 24"
         fill="none"
         stroke="#17365D"
         stroke-width="2"
         stroke-linecap="round"
         stroke-linejoin="round">
        <rect x="2" y="4" width="20" height="16" rx="2"/>
        <path d="m2 6 10 7 10-7"/>
    </svg>

    <input
        id="email"
        name="email"
        type="email"
        placeholder="E-mail"
        aria-label="E-mail"
        autocomplete="username"
        required
        autofocus
        style="
            flex: 1;
            width: 100%;
            padding: 0;
            border: none;
            outline: none;
            box-shadow: none;
            background: transparent;
            font-size: 16px;
            color: #17365D;
        "
    >
</div>
   

              
<div style="
    display: flex;
    align-items: center;
    gap: 12px;
    height: 50px;
    margin: 12px 0;
    padding: 0 15px;
    background: rgba(255, 255, 255, 0.95);
    border: 1px solid #D5DFEA;
    border-radius: 10px;
">
    <!-- Icone do cadeado -->
    <svg width="22" height="22"
         viewBox="0 0 24 24"
         fill="none"
         stroke="#17365D"
         stroke-width="2"
         stroke-linecap="round"
         stroke-linejoin="round">
        <rect x="4" y="10" width="16" height="12" rx="2"/>
        <path d="M8 10V7a4 4 0 0 1 8 0v3"/>
    </svg>

    <input
        id="senha"
        name="senha"
        type="password"
        placeholder="Senha"
        aria-label="Senha"
        autocomplete="current-password"
        required
        style="
            flex: 1;
            min-width: 0;
            padding: 0;
            border: none;
            outline: none;
            box-shadow: none;
            background: transparent;
            font-size: 16px;
            color: #17365D;
        "
    >

    <!-- Mostrar ou ocultar senha -->
    <button
        type="button"
        aria-label="Mostrar senha"
        title="Mostrar ou ocultar senha"
        onclick="
            var campo = document.getElementById('senha');
            campo.type = campo.type === 'password' ? 'text' : 'password';
            this.setAttribute('aria-label',
                campo.type === 'password' ? 'Mostrar senha' : 'Ocultar senha');
        "
        style="
            width: auto;
            margin: 0;
            padding: 4px;
            background: transparent;
            border: none;
            color: #17365D;
            cursor: pointer;
        "
    >
        <svg width="23" height="23"
             viewBox="0 0 24 24"
             fill="none"
             stroke="currentColor"
             stroke-width="2"
             stroke-linecap="round"
             stroke-linejoin="round">
            <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/>
            <circle cx="12" cy="12" r="3"/>
        </svg>
    </button>
</div>
     

                  
<button type="submit" style="
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 12px;
    width: 100%;
    height: 54px;
    margin-top: 22px;
    padding: 12px 20px;
    background: linear-gradient(180deg, #14518A, #082E59);
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    font-size: 16px;
    font-weight: bold;
    font-family: Arial, sans-serif;
    box-shadow: 0 5px 12px rgba(10, 40, 75, 0.18);
    cursor: pointer;
">
    <svg width="23" height="23"
         viewBox="0 0 24 24"
         fill="none"
         stroke="currentColor"
         stroke-width="2"
         stroke-linecap="round"
         stroke-linejoin="round">
        <path d="M10 17l5-5-5-5"/>
        <path d="M15 12H3"/>
        <path d="M12 3h6a3 3 0 0 1 3 3v12a3 3 0 0 1-3 3h-6"/>
    </svg>

    <span>Entrar no sistema</span>
</button>
  
                </form>
            </div>
        </body>
        </html>
    """, erro=erro)

# ==========================================
# SAIR DO SISTEMA
# ==========================================

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ==========================================
# VENDAS DO MES
# ==========================================


@app.route("/vendas", methods=["GET", "POST"])
def vendas():

    mes_atual = date.today().strftime("%Y-%m")
    empresa_id = session["empresa_id"]

   
    # Registro seguro de uma venda
    if request.method == "POST":
        from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
        from hmac import compare_digest

        token = request.form.get("csrf_token", "")
        token_esperado = session.get("csrf_vendas", "")

        if not token or not token_esperado or not compare_digest(
            token, token_esperado
        ):
            return "Solicitacao de venda nao autorizada.", 403

        try:
            cliente_id = int(request.form.get("cliente_id", ""))
            produto_id = int(request.form.get("produto_id", ""))
            quantidade = int(request.form.get("quantidade", ""))
            vendedor_texto = request.form.get("vendedor_id", "").strip()
            vendedor_id = int(vendedor_texto) if vendedor_texto else None
        except (ValueError, TypeError):
            return "Cliente, produto, vendedor ou quantidade inválida.", 400

        if cliente_id <= 0 or produto_id <= 0 or quantidade <= 0:
            return "Informe dados validos para a venda.", 400

        conexao_venda = conectar()

        try:
            # Garante que as operacoes sejam feitas juntas
            conexao_venda.execute("BEGIN IMMEDIATE")

            cliente = conexao_venda.execute("""
                SELECT id FROM clientes
                WHERE id = ? AND empresa_id = ?
            """, (cliente_id, empresa_id)).fetchone()

            if cliente is None:
                raise ValueError("Cliente nao encontrado.")

            vendedores_ativos = conexao_venda.execute("""
                SELECT id, nome
                FROM colaboradores
                WHERE empresa_id = ? AND situacao = 'Ativo'
                  AND comissionado = 1
                ORDER BY nome
            """, (empresa_id,)).fetchall()

            if vendedores_ativos and vendedor_id is None:
                raise ValueError("Selecione o vendedor responsável pela venda.")

            percentual_aplicado = None
            valor_comissao = None
            if vendedor_id is not None:
                vendedor = conexao_venda.execute("""
                    SELECT id FROM colaboradores
                    WHERE id = ? AND empresa_id = ?
                      AND situacao = 'Ativo' AND comissionado = 1
                """, (vendedor_id, empresa_id)).fetchone()
                if vendedor is None:
                    raise ValueError("Vendedor não encontrado ou não habilitado.")

                configuracao_comissao = conexao_venda.execute("""
                    SELECT percentual_comissao, base_comissao
                    FROM rh_configuracoes
                    WHERE empresa_id = ?
                """, (empresa_id,)).fetchone()
                if (
                    configuracao_comissao is None
                    or configuracao_comissao["percentual_comissao"] is None
                ):
                    raise ValueError("Configure o percentual de comissão no RH.")

                percentual_aplicado = Decimal(
                    str(configuracao_comissao["percentual_comissao"])
                )
                base_aplicada = (
                    configuracao_comissao["base_comissao"] or "empresa"
                )
                if base_aplicada not in ("empresa", "individual"):
                    raise ValueError("A base de comissão configurada é inválida.")
                if (
                    not percentual_aplicado.is_finite()
                    or percentual_aplicado < 0
                    or percentual_aplicado > 100
                ):
                    raise ValueError("O percentual de comissão configurado é inválido.")

            produto = conexao_venda.execute("""
                SELECT id, nome, preco_venda, quantidade_estoque
                FROM produtos
                WHERE id = ? AND empresa_id = ?
            """, (produto_id, empresa_id)).fetchone()

            if produto is None:
                raise ValueError("Produto nao encontrado.")

            if quantidade > produto["quantidade_estoque"]:
                raise ValueError("Estoque insuficiente.")

            try:
                preco = Decimal(str(produto["preco_venda"]))
                if not preco.is_finite() or preco < 0:
                    raise InvalidOperation
                preco = preco.quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            except (InvalidOperation, TypeError):
                raise ValueError("Preco do produto invalido.")

            total = preco * quantidade
            valor_comissao = None
            if percentual_aplicado is not None:
                valor_comissao = (
                    total * percentual_aplicado / Decimal("100")
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            data_venda = date.today().isoformat()

            # Desconta o estoque somente se houver saldo
            atualizacao = conexao_venda.execute("""
                UPDATE produtos
                SET quantidade_estoque = quantidade_estoque - ?
                WHERE id = ?
                  AND empresa_id = ?
                  AND quantidade_estoque >= ?
            """, (quantidade, produto_id, empresa_id, quantidade))

            if atualizacao.rowcount != 1:
                raise ValueError("Estoque insuficiente.")

            # Registra a venda
            registro = conexao_venda.execute("""
                INSERT INTO vendas
                    (empresa_id, cliente_id, data_venda,
                     valor_total, situacao, vendedor_id)
                VALUES (?, ?, ?, ?, 'Concluida', ?)
            """, (
                empresa_id, cliente_id, data_venda, float(total), vendedor_id
            ))

            venda_id = registro.lastrowid

            if vendedor_id is not None and percentual_aplicado is not None:
                if base_aplicada == "individual":
                    conexao_venda.execute("""
                        INSERT INTO comissoes (
                            empresa_id, venda_id, colaborador_id, competencia,
                            percentual, valor, situacao
                        )
                        VALUES (?, ?, ?, ?, ?, ?, 'Pendente de conferência')
                    """, (
                        empresa_id, venda_id, vendedor_id,
                        data_venda[:7], float(percentual_aplicado),
                        float(valor_comissao)
                    ))
                else:
                    for colaborador in vendedores_ativos:
                        conexao_venda.execute("""
                            INSERT INTO rh_comissoes_itens (
                                empresa_id, colaborador_id, origem, venda_id,
                                competencia, percentual, valor
                            )
                            VALUES (?, ?, 'vendas_empresa', ?, ?, ?, ?)
                        """, (
                            empresa_id, colaborador["id"], venda_id,
                            data_venda[:7], float(percentual_aplicado),
                            float(valor_comissao)
                        ))

            # Registra o produto vendido
            conexao_venda.execute("""
                INSERT INTO itens_venda
                    (empresa_id, venda_id, produto_id,
                     quantidade, preco_unitario, valor_total)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                empresa_id, venda_id, produto_id,
                quantidade, float(preco), float(total)
            ))

            # Registra a saida no historico do estoque
            conexao_venda.execute("""
                INSERT INTO movimentacoes_estoque
                    (empresa_id, produto_id, tipo,
                     quantidade, motivo, data_movimentacao)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                empresa_id, produto_id, "Saída",
                quantidade, f"Venda #{venda_id}", data_venda
            ))

            conexao_venda.commit()

        except ValueError as erro:
            conexao_venda.rollback()
            return f"Venda nao registrada: {erro}", 400

        except Exception:
            conexao_venda.rollback()
            raise

        finally:
            conexao_venda.close()

        return redirect(url_for("vendas"))

    # Prepara protecao para o formulario de vendas
    if not session.get("csrf_vendas"):
        from secrets import token_urlsafe
        session["csrf_vendas"] = token_urlsafe(32)
 

    conexao = conectar()

    try:
        lista_vendas = conexao.execute("""
            SELECT
                v.id,
                v.data_venda,
                v.valor_total,
                v.situacao,
                COALESCE(vend.nome, 'Não informado') AS vendedor,
                COALESCE(cm.percentual, item.percentual) AS percentual_comissao,
                COALESCE(cm.valor, item.valor) AS valor_comissao,
                COALESCE(cm.situacao, item.situacao) AS situacao_comissao,
                COALESCE(c.nome, 'Não informado') AS cliente,
                COALESCE((
                    SELECT GROUP_CONCAT(
                        COALESCE(p.nome, 'Produto nao encontrado')
                        || ' - ' || iv.quantidade || ' un.',
                        ', '
                    )
                    FROM itens_venda iv
                    LEFT JOIN produtos p
                        ON p.id = iv.produto_id
                        AND p.empresa_id = iv.empresa_id
                    WHERE iv.venda_id = v.id
                      AND iv.empresa_id = v.empresa_id
                ), 'Sem itens') AS itens
   
            FROM vendas v
            LEFT JOIN clientes c
                ON c.id = v.cliente_id
                AND c.empresa_id = v.empresa_id
            LEFT JOIN colaboradores vend
                ON vend.id = v.vendedor_id
                AND vend.empresa_id = v.empresa_id
            LEFT JOIN comissoes cm
                ON cm.venda_id = v.id
                AND cm.empresa_id = v.empresa_id
            LEFT JOIN rh_comissoes_itens item
                ON item.venda_id = v.id
                AND item.colaborador_id = v.vendedor_id
                AND item.empresa_id = v.empresa_id
                AND item.origem = 'vendas_empresa'
            WHERE v.empresa_id = ?
              AND substr(v.data_venda, 1, 7) = ?
            ORDER BY v.data_venda DESC, v.id DESC
        """, (empresa_id, mes_atual)).fetchall()

     
        # Indicadores de vendas do mes
        total_vendas_mes = len(lista_vendas)

        faturamento_mes = sum(
            float(venda["valor_total"] or 0)
            for venda in lista_vendas
        )
   

     
        # Clientes disponíveis para venda
        lista_clientes = conexao.execute("""
            SELECT id, nome
            FROM clientes
            WHERE empresa_id = ?
            ORDER BY nome
        """, (empresa_id,)).fetchall()

        # Produtos disponíveis para venda
        lista_produtos = conexao.execute("""
            SELECT id, codigo, nome, preco_venda,
                   quantidade_estoque
            FROM produtos
            WHERE empresa_id = ?
            ORDER BY nome
        """, (empresa_id,)).fetchall()

        vendedores = conexao.execute("""
            SELECT id, nome
            FROM colaboradores
            WHERE empresa_id = ? AND situacao = 'Ativo'
              AND comissionado = 1
            ORDER BY nome
        """, (empresa_id,)).fetchall()

        configuracao_comissao = conexao.execute("""
            SELECT percentual_comissao, base_comissao,
                   percentual_comissao_locacao
            FROM rh_configuracoes
            WHERE empresa_id = ?
        """, (empresa_id,)).fetchone()
        percentual_comissao = (
            configuracao_comissao["percentual_comissao"]
            if configuracao_comissao else None
        )
        base_comissao = (
            configuracao_comissao["base_comissao"]
            if configuracao_comissao else "empresa"
        )
   

    finally:
        conexao.close()

    return render_template("vendas.html",
        vendas=lista_vendas,
        mes=date.today().strftime("%m/%Y"),
        clientes=lista_clientes,
        produtos=lista_produtos,
        vendedores=vendedores,
        percentual_comissao=percentual_comissao,
        base_comissao=base_comissao,
        total_vendas_mes=total_vendas_mes,
        faturamento_mes=faturamento_mes
    )





if __name__ == "__main__":
    app.run(debug=True)


