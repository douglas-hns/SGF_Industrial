from flask import Flask, render_template, render_template_string, request, redirect, url_for, session, send_file, jsonify
from werkzeug.security import check_password_hash, generate_password_hash
from pathlib import Path
from banco import conectar, criar_tabelas
from excel_exportacao import construir_planilha_excel
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re


def converter_valor_monetario_br(valor_texto):
    """Converte valores monetários brasileiros para Decimal com duas casas."""
    texto = str(valor_texto if valor_texto is not None else "").strip()
    if not texto:
        raise InvalidOperation("Valor monetário vazio")
    texto = texto.replace("R$", "").replace(" ", "")
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d{1,2})?|\d+\.\d{1,2}", texto):
        raise InvalidOperation("Formato monetário inválido")
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    valor = Decimal(texto).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if not valor.is_finite():
        raise InvalidOperation("Valor monetário inválido")
    return valor
try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        FUSO_SGF = ZoneInfo("America/Sao_Paulo")
    except ZoneInfoNotFoundError:
        FUSO_SGF = timezone(timedelta(hours=-3), "BRT")
except ImportError:
    FUSO_SGF = timezone(timedelta(hours=-3), "BRT")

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


def agora_sgf():
    return datetime.now(FUSO_SGF)


def formatar_data_hora_br(valor):
    if not valor:
        return "—"
    try:
        instante = datetime.fromisoformat(str(valor))
        if instante.tzinfo is None:
            instante = instante.replace(tzinfo=FUSO_SGF)
        return instante.astimezone(FUSO_SGF).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return valor


def horario_usuario_permitido(conexao, usuario_id, instante=None):
    instante = instante or agora_sgf()
    horarios = conexao.execute("""
        SELECT dia_semana, hora_inicio, hora_fim
        FROM usuario_horarios WHERE usuario_id = ?
    """, (usuario_id,)).fetchall()
    if not horarios:
        return True, None

    hora_atual = instante.strftime("%H:%M")
    for horario in horarios:
        if (
            horario["dia_semana"] == instante.isoweekday()
            and horario["hora_inicio"] <= hora_atual < horario["hora_fim"]
        ):
            return True, None

    fim_programado = None
    for horario in horarios:
        if (
            horario["dia_semana"] == instante.isoweekday()
            and hora_atual >= horario["hora_fim"]
        ):
            hora_fim = datetime.strptime(
                horario["hora_fim"], "%H:%M"
            ).time()
            fim_programado = datetime.combine(
                instante.date(), hora_fim, tzinfo=FUSO_SGF
            )
            break
    return False, fim_programado


app.jinja_env.filters["numero_br"] = formatar_numero_br
app.jinja_env.filters["moeda_br"] = formatar_moeda_br
app.jinja_env.filters["data_br"] = formatar_data_br
app.jinja_env.filters["mes_br"] = formatar_mes_br
app.jinja_env.filters["data_hora_br"] = formatar_data_hora_br

app.secret_key = (
    Path.home() / ".sgf_industrial_secret_key"
).read_text(encoding="utf-8").strip()

# Prepara o banco de dados
criar_tabelas()


MODULOS_ACESSO = {
    "visao_geral": "Visão geral",
    "vendas": "Vendas",
    "locacoes": "Locações",
    "supervisao_comercial": "Supervisão comercial",
    "painel_tv": "Modo TV Comercial",
    "estoque_consulta": "Consulta de estoque",
    "logistica": "Logística",
    "rh": "Recursos Humanos",
    "financeiro": "Financeiro",
}

ENDPOINTS_POR_MODULO = {
    "visao_geral": {"inicio", "api_dashboard_vendas"},
    "vendas": {
        "clientes", "editar_cliente", "excluir_cliente", "vendas",
        "propostas", "visualizar_proposta", "revisar_proposta",
        "atualizar_situacao_proposta",
        "enviar_proposta_email",
    },
    "locacoes": {
        "clientes", "editar_cliente", "excluir_cliente",
        "locacoes", "devolver_locacao",
    },
    "painel_tv": {"painel_comercial_tv", "api_painel_comercial_tv"},
    "estoque_consulta": {"estoque_consulta"},
    "logistica": {
        "equipamentos", "editar_equipamento", "excluir_equipamento",
        "calibracoes", "editar_calibracao", "imprimir_calibracao",
        "produtos", "movimentacoes_estoque", "pedidos_logistica",
        "atualizar_logistica_proposta", "locacoes_logistica",
        "atualizar_etapa_locacao",
    },
    "rh": {
        "recursos_humanos", "editar_colaborador", "rh_acessos",
        "rh_acessos_editar",
    },
    "financeiro": {
        "contas_receber", "contas_pagar", "pagar_conta", "receber_conta",
        "fechamento_mensal", "fechamento_anual", "fluxo_caixa",
        "propostas", "visualizar_proposta", "analisar_propostas",
        "decidir_proposta_financeira",
    },
    "supervisao_comercial": {
        "supervisao_comercial", "propostas", "visualizar_proposta",
    },
}


def modulos_do_perfil(perfil):
    if perfil == "Proprietario":
        return set(MODULOS_ACESSO)
    if perfil == "Financeiro":
        return set(MODULOS_ACESSO) - {"supervisao_comercial"}
    if perfil == "Logistica":
        return {"logistica"}
    if perfil == "Comercial":
        return {"vendas", "estoque_consulta"}
    return set()


def exigir_proprietario():
    if session.get("perfil") != "Proprietario":
        return "Somente o administrador do sistema pode alterar acessos.", 403
    return None


def setores_comerciais_usuario():
    if session.get("perfil") == "Proprietario":
        return {"vendas", "locacoes"}
    modulos = set(session.get("modulos", []))
    if session.get("perfil") == "Financeiro" and "supervisao_comercial" not in modulos:
        return set()
    if "supervisao_comercial" in modulos:
        return {"vendas", "locacoes"}
    if "comercial" in modulos:  # compatibilidade de sessão antiga
        modulos.add("vendas")
    return modulos & {"vendas", "locacoes"}


def pode_ver_todos_os_setores_comerciais():
    return (
        session.get("perfil") == "Proprietario"
        or "supervisao_comercial" in session.get("modulos", [])
    )


def normalizar_modulos_acesso(modulos):
    modulos = set(modulos)
    if "comercial" in modulos:
        modulos.discard("comercial")
        modulos.add("vendas")
    return modulos


def filtro_clientes_por_setor(setores):
    condicoes = []
    if "vendas" in setores:
        condicoes.append("cliente_vendas = 1")
    if "locacoes" in setores:
        condicoes.append("cliente_locacoes = 1")
    return "(" + " OR ".join(condicoes or ["0 = 1"]) + ")"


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
    agora = agora_sgf()
    agora_texto = agora.isoformat(timespec="seconds")
    usuario_sessao_id = session.get("usuario_sessao_id")
    bloqueio_horario = False

    try:
        usuario = conexao.execute("""
            SELECT id, nome, perfil, colaborador_id,
                   acesso_personalizado, deve_alterar_senha
            FROM usuarios
            WHERE id = ? AND empresa_id = ? AND ativo = 1
        """, (usuario_id, empresa_id)).fetchone()

        if usuario is None:
            if usuario_sessao_id:
                conexao.execute("""
                    UPDATE usuario_sessoes
                    SET fim_em = ?, motivo_fim = 'Login desativado ou removido'
                    WHERE id = ? AND usuario_id = ? AND fim_em IS NULL
                """, (agora_texto, usuario_sessao_id, usuario_id))
                conexao.commit()
            conexao.close()
            session.clear()
            return redirect(url_for("login"))

        if usuario["colaborador_id"]:
            colaborador = conexao.execute("""
                SELECT situacao FROM colaboradores
                WHERE id = ? AND empresa_id = ?
            """, (usuario["colaborador_id"], empresa_id)).fetchone()
            if colaborador is None or colaborador["situacao"] != "Ativo":
                conexao.execute("""
                    UPDATE usuario_sessoes
                    SET fim_em = ?, motivo_fim = 'Colaborador inativo'
                    WHERE usuario_id = ? AND fim_em IS NULL
                """, (agora_texto, usuario_id))
                conexao.commit()
                conexao.close()
                session.clear()
                return redirect(url_for("login"))

        permitido, fim_programado = horario_usuario_permitido(
            conexao, usuario_id, agora
        )
        sessao_atual = None
        if usuario_sessao_id:
            sessao_atual = conexao.execute("""
                SELECT id, ultima_atividade FROM usuario_sessoes
                WHERE id = ? AND usuario_id = ? AND fim_em IS NULL
            """, (usuario_sessao_id, usuario_id)).fetchone()
            if sessao_atual is None:
                sessao_encerrada = conexao.execute("""
                    SELECT id FROM usuario_sessoes
                    WHERE id = ? AND usuario_id = ? AND fim_em IS NOT NULL
                """, (usuario_sessao_id, usuario_id)).fetchone()
                if sessao_encerrada:
                    conexao.close()
                    session.clear()
                    return redirect(url_for("login"))

        if not permitido:
            if sessao_atual:
                fim_sessao = (
                    fim_programado.isoformat(timespec="seconds")
                    if fim_programado else sessao_atual["ultima_atividade"]
                )
                motivo = (
                    'Fim do horário permitido' if fim_programado
                    else 'Acesso fora dos dias ou horários permitidos'
                )
                conexao.execute("""
                    UPDATE usuario_sessoes SET fim_em = ?, motivo_fim = ?
                    WHERE id = ? AND fim_em IS NULL
                """, (fim_sessao, motivo, usuario_sessao_id))
                conexao.commit()
            conexao.close()
            session.clear()
            return redirect(url_for("login", horario=1))

        if sessao_atual is None:
            conexao.execute("""
                UPDATE usuario_sessoes
                SET fim_em = ultima_atividade,
                    motivo_fim = 'Sessão anterior encerrada sem logout'
                WHERE usuario_id = ? AND fim_em IS NULL
            """, (usuario_id,))
            cursor_sessao = conexao.execute("""
                INSERT INTO usuario_sessoes (
                    usuario_id, empresa_id, usuario_nome,
                    inicio_em, ultima_atividade
                ) VALUES (?, ?, ?, ?, ?)
            """, (
                usuario_id, empresa_id, usuario["nome"],
                agora_texto, agora_texto
            ))
            usuario_sessao_id = cursor_sessao.lastrowid
            session["usuario_sessao_id"] = usuario_sessao_id
            conexao.commit()
        else:
            conexao.execute("""
                UPDATE usuario_sessoes SET ultima_atividade = ?
                WHERE id = ? AND fim_em IS NULL
            """, (agora_texto, usuario_sessao_id))
            conexao.commit()

        if usuario["acesso_personalizado"]:
            modulos_personalizados = {
                linha["modulo"] for linha in conexao.execute("""
                    SELECT modulo FROM usuario_acessos WHERE usuario_id = ?
                """, (usuario_id,)).fetchall()
            }
            # O acesso antigo Comercial passa a ser somente Vendas.
            modulos_personalizados = normalizar_modulos_acesso(
                modulos_personalizados
            )
        else:
            modulos_personalizados = set()
    finally:
        if conexao:
            try:
                conexao.close()
            except Exception:
                pass

    session["nome"] = usuario["nome"]
    session["perfil"] = usuario["perfil"]
    session["colaborador_id"] = usuario["colaborador_id"]
    session["acesso_personalizado"] = bool(usuario["acesso_personalizado"])

    if (
        usuario["deve_alterar_senha"]
        and request.endpoint not in ("alterar_senha_primeiro_acesso", "logout")
    ):
        return redirect(url_for("alterar_senha_primeiro_acesso"))

    if request.endpoint == "alterar_senha_primeiro_acesso":
        return

    # O proprietário administra os acessos. Perfis atuais mantêm o comportamento
    # existente; contas personalizadas são avaliadas módulo por módulo.
    if usuario["perfil"] == "Proprietario":
        session["modulos"] = list(MODULOS_ACESSO)
        return

    if request.endpoint == "logout":
        return

    if usuario["acesso_personalizado"]:
        modulos = modulos_personalizados
    else:
        modulos = modulos_do_perfil(usuario["perfil"])

    session["modulos"] = sorted(modulos)

    if request.endpoint == "exportar_excel":
        return

    if (
        request.endpoint in ("inicio", "api_dashboard_vendas")
        and not pode_ver_todos_os_setores_comerciais()
    ):
        return "A visão consolidada exige acesso autorizado aos dois setores.", 403

    modulos_necessarios = [
        modulo for modulo, endpoints in ENDPOINTS_POR_MODULO.items()
        if request.endpoint in endpoints
    ]
    if any(modulo in modulos for modulo in modulos_necessarios):
        return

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

@app.route("/clientes/consultar-cep")
def consultar_cep_cliente():
    import json
    import re
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    cep = re.sub(r"\D", "", request.args.get("cep", ""))
    if not re.fullmatch(r"\d{8}", cep):
        return jsonify(erro="Informe um CEP válido com 8 números."), 400

    requisicao = Request(
        f"https://viacep.com.br/ws/{cep}/json/",
        headers={"Accept": "application/json", "User-Agent": "SGF-Industrial/1.0"},
    )
    try:
        with urlopen(requisicao, timeout=8) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
    except HTTPError:
        return jsonify(erro="O serviço de CEP respondeu com erro. Tente novamente."), 502
    except (URLError, TimeoutError, OSError):
        return jsonify(erro="Não foi possível consultar o CEP agora. Verifique a conexão e tente novamente."), 503
    except (json.JSONDecodeError, UnicodeDecodeError):
        return jsonify(erro="O serviço de CEP retornou uma resposta inválida."), 502

    if dados.get("erro"):
        return jsonify(erro="CEP não localizado. Confira os números ou preencha o endereço manualmente."), 404

    return jsonify({
        "cep": dados.get("cep", ""),
        "logradouro": dados.get("logradouro", ""),
        "bairro": dados.get("bairro", ""),
        "cidade": dados.get("localidade", ""),
        "uf": dados.get("uf", ""),
    })

@app.route("/clientes", methods=["GET", "POST"])
def clientes():
    empresa_id = session["empresa_id"]
    setores = setores_comerciais_usuario()

    if request.method == "POST":

        nome = request.form.get("cadastro_cliente_a7", "").strip()
        documento = request.form.get("cadastro_cliente_b4", "").strip()
        telefone = request.form.get("cadastro_cliente_c9", "").strip()
        email = request.form.get("cadastro_cliente_d2", "").strip()
        nome_fantasia = request.form.get("cadastro_cliente_f6", "").strip()
        inscricao_estadual = request.form.get("cadastro_cliente_g2", "").strip()
        inscricao_municipal = request.form.get("cadastro_cliente_h8", "").strip()
        contato_responsavel = request.form.get("cadastro_cliente_i4", "").strip()
        email_fiscal = request.form.get("cadastro_cliente_q6", "").strip()
        cep = request.form.get("cadastro_cliente_j1", "").strip()
        logradouro = request.form.get("cadastro_cliente_k7", "").strip()
        numero_endereco = request.form.get("cadastro_cliente_l3", "").strip()
        complemento = request.form.get("cadastro_cliente_m9", "").strip()
        bairro = request.form.get("cadastro_cliente_n5", "").strip()
        if bairro == "__outro__":
            bairro = request.form.get("cadastro_cliente_n5_outro", "").strip()
        cidade = request.form.get("cadastro_cliente_o2", "").strip()
        if cidade == "__outra__":
            cidade = request.form.get("cadastro_cliente_o2_outra", "").strip()
        uf = request.form.get("cadastro_cliente_p8", "").strip().upper()
        endereco = ", ".join(parte for parte in (
            logradouro, numero_endereco, complemento, bairro, cidade, uf,
            f"CEP {cep}" if cep else ""
        ) if parte) or request.form.get("cadastro_cliente_e6", "").strip()
        if not nome:
            return "Informe a razão social ou o nome completo do cliente.", 400
        pode_vendas = "vendas" in setores
        pode_locacoes = "locacoes" in setores
        cliente_vendas = pode_vendas and (
            request.form.get("cliente_vendas") == "1" if pode_locacoes else True
        )
        cliente_locacoes = pode_locacoes and (
            request.form.get("cliente_locacoes") == "1" if pode_vendas else True
        )
        if not cliente_vendas and not cliente_locacoes:
            return "Selecione Vendas, Locações ou os dois setores para o cliente.", 400

        conexao = conectar()

        conexao.execute("""
            INSERT INTO clientes
            (empresa_id, nome, documento, telefone, email, endereco,
             cliente_vendas, cliente_locacoes, nome_fantasia,
             inscricao_estadual, inscricao_municipal, contato_responsavel, email_fiscal,
             cep, logradouro, numero_endereco, complemento, bairro, cidade, uf)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            empresa_id, nome, documento, telefone, email, endereco,
            int(bool(cliente_vendas)), int(bool(cliente_locacoes)), nome_fantasia,
            inscricao_estadual, inscricao_municipal, contato_responsavel, email_fiscal,
            cep, logradouro, numero_endereco, complemento, bairro, cidade, uf
        ))

        conexao.commit()
        conexao.close()

        return redirect(url_for("clientes"))

    conexao = conectar()

    filtro_setores = filtro_clientes_por_setor(setores)
    busca_cliente = request.args.get("busca", "").strip()[:100]
    filtros_clientes = [filtro_setores]
    parametros_clientes = [empresa_id]
    if busca_cliente:
        filtros_clientes.append("(nome LIKE ? OR documento LIKE ?)")
        parametros_clientes.extend((f"%{busca_cliente}%", f"%{busca_cliente}%"))
    lista_clientes = conexao.execute(f"""
        SELECT * FROM clientes
        WHERE empresa_id = ? AND {' AND '.join(filtros_clientes)}
        ORDER BY nome
    """, tuple(parametros_clientes)).fetchall()

    conexao.close()

    return render_template(
        "clientes.html", lista_clientes=lista_clientes,
        pode_vendas="vendas" in setores,
        pode_locacoes="locacoes" in setores,
        busca_cliente=busca_cliente,
    )


# ==========================================
# EXCLUSÃO DE CLIENTES
# ==========================================

@app.route("/clientes/excluir/<int:id>", methods=["POST"])
def excluir_cliente(id):
    empresa_id = session["empresa_id"]
    filtro_setores = filtro_clientes_por_setor(setores_comerciais_usuario())

    conexao = conectar()

    conexao.execute(f"""
        DELETE FROM clientes
        WHERE id = ? AND empresa_id = ? AND {filtro_setores}
    """, (id, empresa_id))

    conexao.commit()
    conexao.close()

    return redirect(url_for("clientes"))

# ==========================================
# EDIÇÃO DE CLIENTES
# ==========================================

@app.route("/clientes/editar/<int:id>", methods=["GET", "POST"])
def editar_cliente(id):
    empresa_id = session["empresa_id"]
    setores = setores_comerciais_usuario()
    filtro_setores = filtro_clientes_por_setor(setores)

    conexao = conectar()

    if request.method == "POST":

        nome = request.form.get("edicao_cliente_a3", "").strip()
        documento = request.form.get("edicao_cliente_b8", "").strip()
        telefone = request.form.get("edicao_cliente_c1", "").strip()
        email = request.form.get("edicao_cliente_d6", "").strip()
        nome_fantasia = request.form.get("edicao_cliente_f2", "").strip()
        inscricao_estadual = request.form.get("edicao_cliente_g7", "").strip()
        inscricao_municipal = request.form.get("edicao_cliente_h3", "").strip()
        contato_responsavel = request.form.get("edicao_cliente_i9", "").strip()
        email_fiscal = request.form.get("edicao_cliente_q2", "").strip()
        cep = request.form.get("edicao_cliente_j4", "").strip()
        logradouro = request.form.get("edicao_cliente_k1", "").strip()
        numero_endereco = request.form.get("edicao_cliente_l6", "").strip()
        complemento = request.form.get("edicao_cliente_m2", "").strip()
        bairro = request.form.get("edicao_cliente_n8", "").strip()
        if bairro == "__outro__":
            bairro = request.form.get("edicao_cliente_n8_outro", "").strip()
        cidade = request.form.get("edicao_cliente_o5", "").strip()
        if cidade == "__outra__":
            cidade = request.form.get("edicao_cliente_o5_outra", "").strip()
        uf = request.form.get("edicao_cliente_p3", "").strip().upper()
        endereco_informado = ", ".join(parte for parte in (
            logradouro, numero_endereco, complemento, bairro, cidade, uf,
            f"CEP {cep}" if cep else ""
        ) if parte)
        if not nome:
            conexao.close()
            return "Informe a razão social ou o nome completo do cliente.", 400

        atual = conexao.execute(f"""
            SELECT cliente_vendas, cliente_locacoes, endereco FROM clientes
            WHERE id = ? AND empresa_id = ? AND {filtro_setores}
        """, (id, empresa_id)).fetchone()
        if atual is None:
            conexao.close()
            return "Cliente não encontrado.", 404

        endereco = endereco_informado or atual["endereco"] or ""

        if "vendas" in setores and "locacoes" in setores:
            cliente_vendas = request.form.get("cliente_vendas") == "1"
            cliente_locacoes = request.form.get("cliente_locacoes") == "1"
        else:
            cliente_vendas = (
                True if "vendas" in setores else bool(atual["cliente_vendas"])
            )
            cliente_locacoes = (
                True if "locacoes" in setores else bool(atual["cliente_locacoes"])
            )
        if not cliente_vendas and not cliente_locacoes:
            conexao.close()
            return "O cliente precisa pertencer a pelo menos um setor.", 400

        conexao.execute("""
            UPDATE clientes
            SET nome = ?,
                documento = ?,
                telefone = ?,
                email = ?,
                endereco = ?,
                cliente_vendas = ?,
                cliente_locacoes = ?,
                nome_fantasia = ?,
                inscricao_estadual = ?,
                inscricao_municipal = ?,
                contato_responsavel = ?,
                email_fiscal = ?,
                cep = ?,
                logradouro = ?,
                numero_endereco = ?,
                complemento = ?,
                bairro = ?,
                cidade = ?,
                uf = ?
            WHERE id = ? AND empresa_id = ?
        """, (
            nome, documento, telefone, email, endereco,
            int(cliente_vendas), int(cliente_locacoes), nome_fantasia,
            inscricao_estadual, inscricao_municipal, contato_responsavel, email_fiscal,
            cep, logradouro, numero_endereco, complemento, bairro, cidade, uf,
            id, empresa_id
        ))

        conexao.commit()
        conexao.close()

        return redirect(url_for("clientes"))

    cliente = conexao.execute(f"""
        SELECT * FROM clientes
        WHERE id = ? AND empresa_id = ? AND {filtro_setores}
    """, (id, empresa_id)).fetchone()

    conexao.close()

    if cliente is None:
        return "Cliente não encontrado.", 404

    return render_template(
        "editar_cliente.html",
        cliente=cliente,
        pode_vendas="vendas" in setores,
        pode_locacoes="locacoes" in setores,
    )


# ==========================================
# PROPOSTAS COMERCIAIS
# ==========================================

@app.route("/propostas", methods=["GET", "POST"])
def propostas():
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    from hmac import compare_digest
    from secrets import token_urlsafe

    empresa_id = session["empresa_id"]
    ver_todas_propostas = (
        pode_ver_todos_os_setores_comerciais()
        or session.get("perfil") == "Financeiro"
    )
    if (session.get("perfil") != "Financeiro"
        and "vendas" in session.get("modulos", [])
        and not ver_todas_propostas and not session.get("colaborador_id")):
        return "Este login precisa ser vinculado ao colaborador no RH para acessar propostas.", 403
    conexao = conectar()

    if request.method == "POST":
        if (
            session.get("perfil") == "Financeiro"
            or "vendas" not in session.get("modulos", [])
        ):
            conexao.close()
            return "Apenas Vendas pode cadastrar propostas para envio ao cliente.", 403
        token = request.form.get("csrf_token", "")
        esperado = session.get("csrf_propostas", "")
        if not token or not esperado or not compare_digest(token, esperado):
            conexao.close()
            return "Solicitação de proposta não autorizada.", 403

        try:
            cliente_id = int(request.form.get("cliente_id", ""))
            cliente = conexao.execute("""
                SELECT id FROM clientes
                WHERE id = ? AND empresa_id = ? AND cliente_vendas = 1
            """, (cliente_id, empresa_id)).fetchone()
            if cliente is None:
                raise ValueError("Selecione um cliente válido.")

            descricoes = request.form.getlist("descricao[]")
            quantidades = request.form.getlist("quantidade[]")
            precos = request.form.getlist("preco_unitario[]")
            descontos = request.form.getlist("desconto_percentual[]")
            produtos = request.form.getlist("produto_id[]")
            if not descricoes or not (
                len(descricoes) == len(quantidades) == len(precos)
                == len(descontos) == len(produtos)
            ):
                raise ValueError("Adicione ao menos um item à proposta.")

            itens = []
            total = Decimal("0.00")
            for descricao, quantidade_txt, preco_txt, desconto_txt, produto_txt in zip(
                descricoes, quantidades, precos, descontos, produtos
            ):
                descricao = descricao.strip()[:200]
                quantidade = Decimal(quantidade_txt.replace(",", "."))
                preco = Decimal(preco_txt.replace(".", "").replace(",", ".")
                                 if "," in preco_txt else preco_txt)
                desconto = Decimal(
                    desconto_txt.replace(",", ".") or "0"
                )
                if not descricao or not quantidade.is_finite() or quantidade <= 0:
                    raise ValueError("Confira a descrição e a quantidade dos itens.")
                if not preco.is_finite() or preco < 0 or not desconto.is_finite() or not (0 <= desconto <= 100):
                    raise ValueError("Confira o preço dos itens.")

                produto_id = int(produto_txt) if produto_txt else None
                if produto_id is not None:
                    produto = conexao.execute(
                        "SELECT id, nome, preco_venda FROM produtos WHERE id = ? AND empresa_id = ?",
                        (produto_id, empresa_id),
                    ).fetchone()
                    if produto is None:
                        raise ValueError("Um dos produtos selecionados não existe.")
                    descricao = produto["nome"]

                preco_final = (preco * (Decimal("100") - desconto) / Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                valor_item = (quantidade * preco_final).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                total += valor_item
                itens.append((produto_id, descricao, quantidade, preco_final,
                              valor_item, preco, desconto))

            validade = request.form.get("validade", "").strip() or None
            if validade:
                date.fromisoformat(validade)

            vendedor_id = session.get("colaborador_id")
            criada_em = date.today().isoformat()
            cursor = conexao.execute("""
                INSERT INTO propostas (
                    empresa_id, cliente_id, vendedor_id, numero, criada_em,
                    validade, situacao, valor_total, condicoes,
                    prazo_entrega, observacoes
                ) VALUES (?, ?, ?, '', ?, ?, 'Aguardando análise financeira', ?, ?, ?, ?)
            """, (
                empresa_id, cliente_id, vendedor_id, criada_em, validade,
                float(total), request.form.get("condicoes", "").strip()[:2000],
                request.form.get("prazo_entrega", "").strip()[:300],
                request.form.get("observacoes", "").strip()[:2000],
            ))
            proposta_id = cursor.lastrowid
            numero = f"PROP-{date.today().year}-{proposta_id:05d}"
            conexao.execute(
                "UPDATE propostas SET numero = ? WHERE id = ? AND empresa_id = ?",
                (numero, proposta_id, empresa_id),
            )
            conexao.executemany("""
                INSERT INTO itens_proposta (
                    empresa_id, proposta_id, produto_id, descricao,
                    quantidade, preco_unitario, valor_total,
                    preco_referencia, desconto_percentual
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [
                (empresa_id, proposta_id, *item) for item in itens
            ])
            conexao.commit()
            conexao.close()
            return redirect(url_for("visualizar_proposta", id=proposta_id))
        except (ValueError, InvalidOperation, TypeError) as erro:
            conexao.rollback()
            conexao.close()
            return str(erro), 400
        except Exception:
            conexao.rollback()
            conexao.close()
            raise

    if not session.get("csrf_propostas"):
        session["csrf_propostas"] = token_urlsafe(32)

    clientes = conexao.execute("""
        SELECT id, nome FROM clientes
        WHERE empresa_id = ? AND cliente_vendas = 1 ORDER BY nome
    """, (empresa_id,)).fetchall()
    produtos = conexao.execute("""
        SELECT id, nome, preco_venda FROM produtos
        WHERE empresa_id = ? ORDER BY nome
    """, (empresa_id,)).fetchall()
    situacoes_proposta = (
        "Aguardando análise financeira", "Revisão necessária",
        "Aguardando envio ao cliente", "Enviada ao cliente",
        "Aceita pelo cliente", "Recusada pelo cliente", "Expirada",
    )
    situacoes_financeiras = ("Aguardando análise", "Aprovada", "Reprovada")
    busca_proposta = request.args.get("busca", "").strip()[:100]
    situacao_proposta = request.args.get("situacao", "").strip()
    situacao_financeira = request.args.get("financeiro", "").strip()

    filtros_sql = ["p.empresa_id = ?"]
    parametros_propostas = [empresa_id]
    if not ver_todas_propostas:
        filtros_sql.append("p.vendedor_id = ?")
        parametros_propostas.append(session.get("colaborador_id"))
    if busca_proposta:
        filtros_sql.append("(c.nome LIKE ? OR p.numero LIKE ?)")
        parametros_propostas.extend((f"%{busca_proposta}%", f"%{busca_proposta}%"))
    if situacao_proposta in situacoes_proposta:
        filtros_sql.append("p.situacao = ?")
        parametros_propostas.append(situacao_proposta)
    else:
        situacao_proposta = ""
    if situacao_financeira in situacoes_financeiras:
        filtros_sql.append("p.situacao_financeira = ?")
        parametros_propostas.append(situacao_financeira)
    else:
        situacao_financeira = ""

    lista = conexao.execute("""
        SELECT p.id, p.numero, p.criada_em, p.validade, p.situacao,
               p.valor_total, p.situacao_financeira, c.nome AS cliente
        FROM propostas p
        JOIN clientes c ON c.id = p.cliente_id AND c.empresa_id = p.empresa_id
        WHERE """ + " AND ".join(filtros_sql) + """
        ORDER BY p.id DESC
    """, tuple(parametros_propostas)).fetchall()
    conexao.close()
    return render_template(
        "propostas.html", clientes=clientes, produtos=produtos,
        propostas=lista, csrf_token=session["csrf_propostas"],
        busca_proposta=busca_proposta,
        situacao_proposta=situacao_proposta,
        situacao_financeira=situacao_financeira,
        situacoes_proposta=situacoes_proposta,
        situacoes_financeiras=situacoes_financeiras,
        pode_criar_proposta=(session.get("perfil") != "Financeiro"
                             and "vendas" in session.get("modulos", [])),
    )


@app.route("/propostas/<int:id>/revisar", methods=["GET", "POST"])
def revisar_proposta(id):
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    from hmac import compare_digest
    from secrets import token_urlsafe

    if (
        session.get("perfil") == "Financeiro"
        or "vendas" not in session.get("modulos", [])
    ):
        return "Somente Vendas pode revisar propostas.", 403

    if not session.get("csrf_propostas"):
        session["csrf_propostas"] = token_urlsafe(32)

    empresa_id = session["empresa_id"]
    conexao = conectar()
    ver_todas_propostas = pode_ver_todos_os_setores_comerciais()
    proposta = conexao.execute("""
        SELECT p.*, c.nome AS cliente
        FROM propostas p
        JOIN clientes c ON c.id = p.cliente_id AND c.empresa_id = p.empresa_id
        WHERE p.id = ? AND p.empresa_id = ?
          AND (? = 1 OR p.vendedor_id = ?)
    """, (id, empresa_id, int(ver_todas_propostas),
          session.get("colaborador_id"))).fetchone()
    if proposta is None:
        conexao.close()
        return "Proposta não encontrada.", 404
    if (
        proposta["situacao_financeira"] != "Reprovada"
        or proposta["situacao"] != "Revisão necessária"
    ):
        conexao.close()
        return "Esta proposta não está aguardando revisão.", 409

    itens_atuais = conexao.execute("""
        SELECT id, produto_id, descricao, quantidade, preco_unitario,
               valor_total, preco_referencia, desconto_percentual
        FROM itens_proposta
        WHERE empresa_id = ? AND proposta_id = ?
        ORDER BY id
    """, (empresa_id, id)).fetchall()
    produtos = conexao.execute("""
        SELECT id, nome, preco_venda FROM produtos
        WHERE empresa_id = ? ORDER BY nome
    """, (empresa_id,)).fetchall()

    erro = None
    if request.method == "POST":
        token = request.form.get("csrf_token", "")
        esperado = session.get("csrf_propostas", "")
        if not token or not esperado or not compare_digest(token, esperado):
            conexao.close()
            return "Solicitação de revisão não autorizada.", 403

        try:
            descricoes = request.form.getlist("descricao[]")
            quantidades = request.form.getlist("quantidade[]")
            precos = request.form.getlist("preco_unitario[]")
            descontos = request.form.getlist("desconto_percentual[]")
            produtos_selecionados = request.form.getlist("produto_id[]")
            if not descricoes or not (
                len(descricoes) == len(quantidades) == len(precos)
                == len(descontos) == len(produtos_selecionados)
            ):
                raise ValueError("Adicione ao menos um item à proposta.")

            itens = []
            total = Decimal("0.00")
            for descricao, quantidade_txt, preco_txt, desconto_txt, produto_txt in zip(
                descricoes, quantidades, precos, descontos, produtos_selecionados
            ):
                descricao = descricao.strip()[:200]
                quantidade = Decimal(quantidade_txt.replace(",", "."))
                preco = Decimal(
                    preco_txt.replace(".", "").replace(",", ".")
                    if "," in preco_txt else preco_txt
                )
                desconto = Decimal((desconto_txt or "0").replace(",", "."))
                if not descricao or not quantidade.is_finite() or quantidade <= 0:
                    raise ValueError("Confira a descrição e a quantidade dos itens.")
                if (
                    not preco.is_finite() or preco < 0
                    or not desconto.is_finite() or not (0 <= desconto <= 100)
                ):
                    raise ValueError("Confira o preço e o desconto dos itens.")

                produto_id = int(produto_txt) if produto_txt else None
                if produto_id is not None:
                    produto = conexao.execute("""
                        SELECT id, nome, preco_venda FROM produtos
                        WHERE id = ? AND empresa_id = ?
                    """, (produto_id, empresa_id)).fetchone()
                    if produto is None:
                        raise ValueError("Um dos produtos selecionados não existe.")
                    descricao = produto["nome"]

                preco_final = (
                    preco * (Decimal("100") - desconto) / Decimal("100")
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                valor_item = (quantidade * preco_final).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                total += valor_item
                itens.append((produto_id, descricao, quantidade, preco_final,
                              valor_item, preco, desconto))

            validade = request.form.get("validade", "").strip() or None
            if validade:
                date.fromisoformat(validade)

            atualizacao = conexao.execute("""
                UPDATE propostas SET validade = ?, situacao = ?,
                    situacao_financeira = 'Aguardando análise', valor_total = ?,
                    condicoes = ?, prazo_entrega = ?, observacoes = ?,
                    financeiro_responsavel = NULL, financeiro_decidido_em = NULL
                WHERE id = ? AND empresa_id = ?
                  AND situacao_financeira = 'Reprovada'
                  AND situacao = 'Revisão necessária'
            """, (
                validade, "Aguardando análise financeira", float(total),
                request.form.get("condicoes", "").strip()[:2000],
                request.form.get("prazo_entrega", "").strip()[:300],
                request.form.get("observacoes", "").strip()[:2000],
                id, empresa_id,
            ))
            if atualizacao.rowcount != 1:
                conexao.rollback()
                conexao.close()
                return "A proposta foi atualizada por outro usuário. Abra-a novamente.", 409
            conexao.execute(
                "DELETE FROM itens_proposta WHERE empresa_id = ? AND proposta_id = ?",
                (empresa_id, id),
            )
            conexao.executemany("""
                INSERT INTO itens_proposta (
                    empresa_id, proposta_id, produto_id, descricao,
                    quantidade, preco_unitario, valor_total,
                    preco_referencia, desconto_percentual
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [(empresa_id, id, *item) for item in itens])
            conexao.commit()
            conexao.close()
            return redirect(url_for("visualizar_proposta", id=id))
        except (ValueError, InvalidOperation, TypeError) as erro_validacao:
            conexao.rollback()
            erro = str(erro_validacao)

    conexao.close()
    return render_template(
        "editar_proposta.html", proposta=proposta, itens=itens_atuais,
        produtos=produtos, csrf_token=session["csrf_propostas"], erro=erro,
    )


@app.route("/financeiro/propostas")
def analisar_propostas():
    if session.get("perfil") not in ("Proprietario", "Financeiro"):
        return "A análise de propostas é restrita ao Financeiro.", 403
    from secrets import token_urlsafe
    if not session.get("csrf_propostas"):
        session["csrf_propostas"] = token_urlsafe(32)
    conexao = conectar()
    propostas_pendentes = conexao.execute("""
        SELECT p.id, p.numero, p.criada_em, p.validade, p.situacao,
               p.situacao_financeira, p.valor_total, p.condicoes,
               p.condicoes_aprovadas, c.nome AS cliente
        FROM propostas p
        JOIN clientes c ON c.id = p.cliente_id AND c.empresa_id = p.empresa_id
        WHERE p.empresa_id = ?
        ORDER BY CASE WHEN p.situacao_financeira = 'Aguardando análise' THEN 0 ELSE 1 END,
                 p.id DESC
    """, (session["empresa_id"],)).fetchall()
    conexao.close()
    return render_template(
        "analisar_propostas.html", propostas=propostas_pendentes,
        csrf_token=session["csrf_propostas"],
    )


@app.route("/financeiro/propostas/<int:id>/decidir", methods=["POST"])
def decidir_proposta_financeira(id):
    from hmac import compare_digest
    if session.get("perfil") not in ("Proprietario", "Financeiro"):
        return "A análise de propostas é restrita ao Financeiro.", 403
    token = request.form.get("csrf_token", "")
    esperado = session.get("csrf_propostas", "")
    if not token or not esperado or not compare_digest(token, esperado):
        return "Solicitação não autorizada.", 403
    decisao = request.form.get("decisao")
    if decisao not in ("Aprovada", "Reprovada"):
        return "Decisão inválida.", 400
    empresa_id = session["empresa_id"]
    conexao = conectar()
    proposta = conexao.execute("""
        SELECT id, situacao, situacao_financeira FROM propostas
        WHERE id = ? AND empresa_id = ?
    """, (id, empresa_id)).fetchone()
    if proposta is None:
        conexao.close()
        return "Proposta não encontrada.", 404
    if proposta["situacao_financeira"] != "Aguardando análise":
        conexao.close()
        return "Esta proposta já foi analisada.", 409
    condicoes = request.form.get("condicoes_aprovadas", "").strip()[:2000]
    if decisao == "Aprovada" and not condicoes:
        conexao.close()
        return "Descreva as condições aprovadas antes de liberar a proposta.", 400
    agora = agora_sgf().isoformat(timespec="seconds")
    conexao.execute("""
        UPDATE propostas
        SET situacao_financeira = ?, condicoes_aprovadas = ?,
            financeiro_responsavel = ?, financeiro_decidido_em = ?,
            situacao = ?
        WHERE id = ? AND empresa_id = ?
    """, (
        decisao, condicoes, session.get("nome"), agora,
        "Aguardando envio ao cliente" if decisao == "Aprovada" else "Revisão necessária",
        id, empresa_id,
    ))
    conexao.commit()
    conexao.close()
    return redirect(url_for("analisar_propostas"))


@app.route("/propostas/<int:id>")
def visualizar_proposta(id):
    from secrets import token_urlsafe

    if not session.get("csrf_propostas"):
        session["csrf_propostas"] = token_urlsafe(32)
    conexao = conectar()
    ver_todas_propostas = (
        pode_ver_todos_os_setores_comerciais()
        or session.get("perfil") == "Financeiro"
    )
    proposta = conexao.execute("""
        SELECT p.*, c.nome AS cliente, c.documento, c.email, c.telefone,
               c.endereco
        FROM propostas p
        JOIN clientes c ON c.id = p.cliente_id AND c.empresa_id = p.empresa_id
        WHERE p.id = ? AND p.empresa_id = ?
          AND (? = 1 OR p.vendedor_id = ?)
    """, (id, session["empresa_id"],
          int(ver_todas_propostas),
          session.get("colaborador_id"))).fetchone()
    itens = conexao.execute("""
        SELECT descricao, quantidade, preco_unitario, valor_total,
               preco_referencia, desconto_percentual
        FROM itens_proposta WHERE proposta_id = ? AND empresa_id = ?
        ORDER BY id
    """, (id, session["empresa_id"])).fetchall()
    empresa = conexao.execute(
        "SELECT nome, cnpj, telefone, email FROM empresas WHERE id = ?",
        (session["empresa_id"],),
    ).fetchone()
    conexao.close()
    if proposta is None:
        return "Proposta não encontrada.", 404
    return render_template(
        "proposta_imprimir.html", proposta=proposta, itens=itens,
        empresa=empresa, csrf_token=session.get("csrf_propostas", ""),
        pode_vendas=(session.get("perfil") != "Financeiro"
                     and "vendas" in session.get("modulos", [])),
        email_resultado=request.args.get("email_resultado", ""),
    )


def _gerar_pdf_proposta(proposta, itens, empresa):
    import textwrap

    logo_pdf = (Path(app.root_path) / "static" / "kebos-logo-pdf.jpg").read_bytes()

    def linhas(texto, largura=92, negrito=False):
        partes = textwrap.wrap(str(texto or ""), width=largura) or [""]
        return [(parte, negrito) for parte in partes]

    conteudo = []
    nome_empresa = empresa["nome"] if empresa else "SGF Industrial"
    conteudo += linhas(nome_empresa, negrito=True)
    if empresa:
        if empresa["cnpj"]:
            conteudo += linhas(f"CNPJ: {empresa['cnpj']}")
        if empresa["telefone"]:
            conteudo += linhas(f"Telefone: {empresa['telefone']}")
        if empresa["email"]:
            conteudo += linhas(f"E-mail: {empresa['email']}")
    conteudo += [("", False), (f"PROPOSTA COMERCIAL {proposta['numero']}", True)]
    conteudo += linhas(
        f"Emissão: {formatar_data_br(proposta['criada_em'])}    "
        f"Validade: {formatar_data_br(proposta['validade']) if proposta['validade'] else 'Não informada'}"
    )
    conteudo += [("", False), ("CLIENTE", True)]
    conteudo += linhas(proposta["cliente"], negrito=True)
    if proposta["documento"]:
        conteudo += linhas(f"CPF/CNPJ: {proposta['documento']}")
    if proposta["email"]:
        conteudo += linhas(f"E-mail: {proposta['email']}")
    if proposta["telefone"]:
        conteudo += linhas(f"Telefone: {proposta['telefone']}")
    if proposta["endereco"]:
        conteudo += linhas(f"Endereço: {proposta['endereco']}")
    conteudo += [("", False), ("ITENS E VALORES", True)]
    for item in itens:
        conteudo += linhas(item["descricao"], negrito=True)
        conteudo += linhas(
            f"Quantidade: {formatar_numero_br(item['quantidade'])} | "
            f"Preço unitário: {formatar_moeda_br(item['preco_unitario'])} | "
            f"Total: {formatar_moeda_br(item['valor_total'])}"
        )
        if item["desconto_percentual"]:
            conteudo += linhas(f"Desconto aplicado: {formatar_numero_br(item['desconto_percentual'])}%")
    conteudo += [("", False), (f"VALOR TOTAL: {formatar_moeda_br(proposta['valor_total'])}", True)]
    if proposta["prazo_entrega"]:
        conteudo += [("", False), ("PRAZO DE ENTREGA/EXECUÇÃO", True)]
        conteudo += linhas(proposta["prazo_entrega"])
    if proposta["condicoes_aprovadas"]:
        conteudo += [("", False), ("CONDIÇÕES COMERCIAIS", True)]
        conteudo += linhas(proposta["condicoes_aprovadas"])
    if proposta["observacoes"]:
        conteudo += [("", False), ("OBSERVAÇÕES", True)]
        conteudo += linhas(proposta["observacoes"])

    paginas = [conteudo[i:i + 49] for i in range(0, len(conteudo), 49)] or [[]]

    def texto_pdf(texto):
        saida = []
        for byte in texto.encode("cp1252", errors="replace"):
            if byte in (40, 41, 92):
                saida.append("\\" + chr(byte))
            elif 32 <= byte <= 126:
                saida.append(chr(byte))
            else:
                saida.append(f"\\{byte:03o}")
        return "".join(saida)

    objetos = [None] * (5 + len(paginas) * 2)
    objetos[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    ids_paginas = [f"{7 + 2 * i} 0 R" for i in range(len(paginas))]
    objetos[1] = (f"<< /Type /Pages /Kids [{' '.join(ids_paginas)}] "
                   f"/Count {len(paginas)} >>").encode("ascii")
    objetos[2] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    objetos[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    objetos[4] = (
        b"<< /Type /XObject /Subtype /Image /Width 2172 /Height 724 "
        b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
        + f"/Length {len(logo_pdf)} >>\nstream\n".encode("ascii")
        + logo_pdf + b"\nendstream"
    )
    for indice, linhas_pagina in enumerate(paginas):
        id_conteudo = 6 + 2 * indice
        id_pagina = id_conteudo + 1
        comandos = []
        if indice == 0:
            comandos.append("q 180 0 0 60 365 750 cm /Logo Do Q")
        y = 790
        for texto, negrito in linhas_pagina:
            fonte = "F2" if negrito else "F1"
            tamanho = 13 if negrito else 10
            comandos.append(
                f"BT /{fonte} {tamanho} Tf 50 {y} Td ({texto_pdf(texto)}) Tj ET"
            )
            y -= 15
        stream = "\n".join(comandos).encode("ascii")
        objetos[id_conteudo - 1] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream + b"\nendstream"
        )
        objetos[id_pagina - 1] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> "
            f"/XObject << /Logo 5 0 R >> >> "
            f"/Contents {id_conteudo} 0 R >>"
        ).encode("ascii")

    pdf = bytearray(b"%PDF-1.4\n%SGF\n")
    offsets = [0]
    for numero, objeto in enumerate(objetos, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{numero} 0 obj\n".encode("ascii"))
        pdf.extend(objeto)
        pdf.extend(b"\nendobj\n")
    inicio_xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objetos) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for deslocamento in offsets[1:]:
        pdf.extend(f"{deslocamento:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\n"
        f"startxref\n{inicio_xref}\n%%EOF".encode("ascii")
    )
    return bytes(pdf)


@app.route("/propostas/<int:id>/enviar-email", methods=["POST"])
def enviar_proposta_email(id):
    import os
    import re
    import smtplib
    import ssl
    from email.message import EmailMessage
    from hmac import compare_digest

    token = request.form.get("csrf_token", "")
    esperado = session.get("csrf_propostas", "")
    if not token or not esperado or not compare_digest(token, esperado):
        return "Solicitação não autorizada.", 403
    if session.get("perfil") == "Financeiro" or "vendas" not in session.get("modulos", []):
        return "Somente Vendas pode enviar propostas ao cliente.", 403
    destino = request.form.get("email_destino", "").strip()
    if len(destino) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", destino):
        return redirect(url_for("visualizar_proposta", id=id,
                                email_resultado="Informe um e-mail válido para o cliente."))

    conexao = conectar()
    proposta = conexao.execute("""
        SELECT p.*, c.nome AS cliente, c.documento, c.email, c.telefone, c.endereco
        FROM propostas p JOIN clientes c ON c.id = p.cliente_id AND c.empresa_id = p.empresa_id
        WHERE p.id = ? AND p.empresa_id = ?
          AND (? = 1 OR p.vendedor_id = ?)
    """, (id, session["empresa_id"], int(pode_ver_todos_os_setores_comerciais()),
          session.get("colaborador_id"))).fetchone()
    if proposta is None:
        conexao.close()
        return "Proposta não encontrada.", 404
    if proposta["situacao_financeira"] != "Aprovada" or proposta["situacao"] not in (
        "Aguardando envio ao cliente", "Enviada ao cliente"
    ):
        conexao.close()
        return "A proposta precisa estar aprovada pelo Financeiro antes do envio.", 409
    itens = conexao.execute("""
        SELECT descricao, quantidade, preco_unitario, valor_total,
               preco_referencia, desconto_percentual
        FROM itens_proposta WHERE empresa_id = ? AND proposta_id = ? ORDER BY id
    """, (session["empresa_id"], id)).fetchall()
    empresa = conexao.execute(
        "SELECT nome, cnpj, telefone, email FROM empresas WHERE id = ?",
        (session["empresa_id"],),
    ).fetchone()
    conexao.close()

    host = os.environ.get("SGF_SMTP_HOST", "").strip()
    usuario_smtp = os.environ.get("SGF_SMTP_USER", "").strip()
    senha_smtp = os.environ.get("SGF_SMTP_PASSWORD", "")
    remetente = os.environ.get("SGF_SMTP_FROM", usuario_smtp).strip()
    try:
        porta = int(os.environ.get("SGF_SMTP_PORT", "587"))
    except ValueError:
        porta = 0
    if not host or not remetente or porta <= 0:
        return redirect(url_for(
            "visualizar_proposta", id=id,
            email_resultado="Configure o serviço de e-mail do SGF antes de enviar."
        ))

    mensagem = EmailMessage()
    mensagem["Subject"] = f"Proposta comercial {proposta['numero']} - {empresa['nome'] if empresa else 'SGF Industrial'}"
    mensagem["From"] = remetente
    mensagem["To"] = destino
    mensagem.set_content(
        f"Olá, {proposta['cliente']}.\n\n"
        f"Segue em anexo a proposta comercial {proposta['numero']}.\n"
        "Se precisar de algum esclarecimento, estamos à disposição.\n\n"
        f"Atenciosamente,\n{empresa['nome'] if empresa else 'SGF Industrial'}"
    )
    pdf = _gerar_pdf_proposta(proposta, itens, empresa)
    mensagem.add_attachment(
        pdf, maintype="application", subtype="pdf",
        filename=f"{proposta['numero']}.pdf",
    )
    try:
        usar_ssl = os.environ.get("SGF_SMTP_SSL", "0").lower() in ("1", "true", "sim")
        contexto_ssl = ssl.create_default_context()
        if usar_ssl:
            with smtplib.SMTP_SSL(host, porta, timeout=20, context=contexto_ssl) as servidor:
                if usuario_smtp:
                    servidor.login(usuario_smtp, senha_smtp)
                servidor.send_message(mensagem)
        else:
            with smtplib.SMTP(host, porta, timeout=20) as servidor:
                servidor.ehlo()
                servidor.starttls(context=contexto_ssl)
                servidor.ehlo()
                if usuario_smtp:
                    servidor.login(usuario_smtp, senha_smtp)
                servidor.send_message(mensagem)
    except (OSError, smtplib.SMTPException):
        return redirect(url_for(
            "visualizar_proposta", id=id,
            email_resultado="Não foi possível enviar agora. Confira as configurações do e-mail e tente novamente."
        ))

    if proposta["situacao"] == "Aguardando envio ao cliente":
        conexao = conectar()
        conexao.execute("""
            UPDATE propostas SET situacao = 'Enviada ao cliente'
            WHERE id = ? AND empresa_id = ?
        """, (id, session["empresa_id"]))
        conexao.commit()
        conexao.close()
    return redirect(url_for("visualizar_proposta", id=id,
                            email_resultado=f"Proposta enviada para {destino}."))


@app.route("/propostas/<int:id>/situacao", methods=["POST"])
def atualizar_situacao_proposta(id):
    from hmac import compare_digest

    token = request.form.get("csrf_token", "")
    esperado = session.get("csrf_propostas", "")
    if not token or not esperado or not compare_digest(token, esperado):
        return "Solicitação não autorizada.", 403
    if session.get("perfil") == "Financeiro" or "vendas" not in session.get("modulos", []):
        return "Somente Vendas pode atualizar o envio e o retorno do cliente.", 403
    situacao = request.form.get("situacao", "")
    if situacao not in ("Enviada ao cliente", "Aceita pelo cliente", "Recusada pelo cliente", "Expirada"):
        return "Situação inválida.", 400
    conexao = conectar()
    proposta = conexao.execute("""
        SELECT situacao_financeira, situacao, vendedor_id FROM propostas
        WHERE id = ? AND empresa_id = ?
    """, (id, session["empresa_id"])).fetchone()
    if proposta is None:
        conexao.close()
        return "Proposta não encontrada.", 404
    if not pode_ver_todos_os_setores_comerciais() and proposta["vendedor_id"] != session.get("colaborador_id"):
        conexao.close()
        return "Esta proposta pertence a outro vendedor.", 403
    if proposta["situacao_financeira"] != "Aprovada":
        conexao.close()
        return "Aguarde a aprovação do Financeiro antes de enviar a proposta.", 409
    if situacao == "Enviada ao cliente" and proposta["situacao"] != "Aguardando envio ao cliente":
        conexao.close()
        return "Esta proposta não está liberada para envio.", 409
    if situacao in ("Aceita pelo cliente", "Recusada pelo cliente", "Expirada") and proposta["situacao"] != "Enviada ao cliente":
        conexao.close()
        return "Registre o envio ao cliente antes do retorno.", 409
    conexao.execute("""
        UPDATE propostas SET situacao = ?,
            etapa_logistica = CASE WHEN ? = 'Aceita pelo cliente'
                THEN 'Aguardando separação' ELSE etapa_logistica END
        WHERE id = ? AND empresa_id = ?
    """, (situacao, situacao, id, session["empresa_id"]))
    conexao.commit()
    conexao.close()
    return redirect(url_for("visualizar_proposta", id=id))


@app.route("/logistica/pedidos")
def pedidos_logistica():
    from secrets import token_urlsafe
    if not session.get("csrf_propostas"):
        session["csrf_propostas"] = token_urlsafe(32)
    conexao = conectar()
    pedidos = conexao.execute("""
        SELECT p.id, p.numero, p.criada_em, p.etapa_logistica,
               p.transportadora, p.codigo_rastreamento, p.data_despacho,
               c.nome AS cliente, c.telefone, c.endereco
        FROM propostas p
        JOIN clientes c ON c.id = p.cliente_id AND c.empresa_id = p.empresa_id
        WHERE p.empresa_id = ? AND p.situacao = 'Aceita pelo cliente'
        ORDER BY p.id DESC
    """, (session["empresa_id"],)).fetchall()
    itens_por_pedido = {}
    for pedido in pedidos:
        itens_por_pedido[pedido["id"]] = conexao.execute("""
            SELECT ip.produto_id, MAX(ip.descricao) AS descricao,
                   SUM(ip.quantidade) AS quantidade,
                   MAX(produto.quantidade_estoque) AS estoque_disponivel
            FROM itens_proposta ip
            LEFT JOIN produtos produto
              ON produto.id = ip.produto_id
             AND produto.empresa_id = ip.empresa_id
            WHERE ip.empresa_id = ? AND ip.proposta_id = ?
            GROUP BY CASE
                WHEN ip.produto_id IS NULL THEN 'manual-' || ip.id
                ELSE 'produto-' || ip.produto_id
            END
            ORDER BY MIN(ip.id)
        """, (session["empresa_id"], pedido["id"])).fetchall()
    conexao.close()
    return render_template("pedidos_logistica.html", pedidos=pedidos,
                           itens_por_pedido=itens_por_pedido,
                           csrf_token=session.get("csrf_propostas", ""))


@app.route("/logistica/pedidos/<int:id>", methods=["POST"])
def atualizar_logistica_proposta(id):
    from hmac import compare_digest
    token = request.form.get("csrf_token", "")
    esperado = session.get("csrf_propostas", "")
    if not token or not esperado or not compare_digest(token, esperado):
        return "Solicitação não autorizada.", 403
    etapa = request.form.get("etapa", "")
    transicoes = {
        "Aguardando separação": {"Aguardando separação", "Em separação"},
        "Em separação": {"Em separação", "Despachada"},
        "Despachada": {"Despachada", "Entregue"},
    }
    transportadora = request.form.get("transportadora", "").strip()[:150]
    rastreio = request.form.get("codigo_rastreamento", "").strip()[:150]
    conexao = conectar()
    proposta = conexao.execute("""
        SELECT etapa_logistica FROM propostas
        WHERE id = ? AND empresa_id = ? AND situacao = 'Aceita pelo cliente'
    """, (id, session["empresa_id"])).fetchone()
    if proposta is None:
        conexao.close()
        return "Pedido de expedição não encontrado.", 404
    etapa_atual = proposta["etapa_logistica"] or "Aguardando separação"
    if etapa not in transicoes.get(etapa_atual, set()):
        conexao.close()
        return "Etapa de expedição inválida.", 400
    if etapa == "Despachada" and not transportadora:
        conexao.close()
        return "Informe a transportadora antes de despachar.", 400
    data_despacho = date.today().isoformat() if etapa == "Despachada" else None
    conexao.execute("""
        UPDATE propostas SET etapa_logistica = ?, transportadora = ?,
            codigo_rastreamento = ?,
            data_despacho = COALESCE(?, data_despacho)
        WHERE id = ? AND empresa_id = ?
    """, (etapa, transportadora or None, rastreio or None, data_despacho,
          id, session["empresa_id"]))
    conexao.commit()
    conexao.close()
    return redirect(url_for("pedidos_logistica"))


@app.route("/metas-comerciais", methods=["GET", "POST"])
def metas_comerciais():
    from decimal import Decimal, InvalidOperation
    from hmac import compare_digest
    from secrets import token_urlsafe

    if session.get("perfil") != "Proprietario":
        return "Somente o administrador pode definir as metas dos setores.", 403

    empresa_id = session["empresa_id"]
    competencia = request.values.get("competencia", date.today().strftime("%Y-%m"))
    try:
        datetime.strptime(competencia, "%Y-%m")
    except ValueError:
        return "Selecione um mês válido.", 400

    if not session.get("csrf_metas_comerciais"):
        session["csrf_metas_comerciais"] = token_urlsafe(32)

    conexao = conectar()
    if request.method == "POST":
        token = request.form.get("csrf_token", "")
        esperado = session.get("csrf_metas_comerciais", "")
        if not token or not esperado or not compare_digest(token, esperado):
            conexao.close()
            return "Solicitação não autorizada.", 403

        competencia = request.form.get("competencia", "").strip()
        try:
            datetime.strptime(competencia, "%Y-%m")
            metas = {}
            for setor in ("vendas", "locacoes"):
                valores = []
                for nivel in (1, 2, 3):
                    texto = request.form.get(f"{setor}_meta_{nivel}", "").strip()
                    valor = Decimal(texto.replace(".", "").replace(",", "."))
                    if not valor.is_finite() or valor <= 0:
                        raise ValueError("As três metas de cada setor devem ser maiores que zero.")
                    valores.append(float(valor))
                if valores != sorted(valores):
                    raise ValueError(f"As metas de {setor} devem crescer da 1ª para a 3ª.")
                for nivel, valor in enumerate(valores, start=1):
                    metas[f"{setor}_meta_{nivel}"] = valor
        except (ValueError, InvalidOperation) as erro:
            conexao.close()
            return str(erro) or "Confira os valores das metas.", 400

        conexao.execute("""
            INSERT INTO metas_comerciais (
                empresa_id, competencia,
                vendas_meta_1, vendas_meta_2, vendas_meta_3,
                locacoes_meta_1, locacoes_meta_2, locacoes_meta_3,
                atualizado_em
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(empresa_id, competencia) DO UPDATE SET
                vendas_meta_1 = excluded.vendas_meta_1,
                vendas_meta_2 = excluded.vendas_meta_2,
                vendas_meta_3 = excluded.vendas_meta_3,
                locacoes_meta_1 = excluded.locacoes_meta_1,
                locacoes_meta_2 = excluded.locacoes_meta_2,
                locacoes_meta_3 = excluded.locacoes_meta_3,
                atualizado_em = excluded.atualizado_em
        """, (
            empresa_id, competencia,
            metas["vendas_meta_1"], metas["vendas_meta_2"], metas["vendas_meta_3"],
            metas["locacoes_meta_1"], metas["locacoes_meta_2"], metas["locacoes_meta_3"],
            agora_sgf().isoformat(timespec="seconds"),
        ))
        conexao.commit()

    metas = conexao.execute("""
        SELECT * FROM metas_comerciais
        WHERE empresa_id = ? AND competencia = ?
    """, (empresa_id, competencia)).fetchone()
    conexao.close()
    return render_template(
        "metas_comerciais.html", metas=metas, competencia=competencia,
        csrf_token=session["csrf_metas_comerciais"],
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


@app.route("/rh/holerite/enviar", methods=["POST"])
def rh_enviar_holerite():
    from hmac import compare_digest
    from uuid import uuid4

    empresa_id = session["empresa_id"]
    token = request.form.get("csrf_token", "")
    token_esperado = session.get("csrf_rh", "")
    if not token or not token_esperado or not compare_digest(token, token_esperado):
        return "Solicitação não autorizada.", 403

    try:
        colaborador_id = int(request.form.get("colaborador_id", ""))
        competencia = request.form.get("competencia", "").strip()
        datetime.strptime(competencia, "%Y-%m")
    except (TypeError, ValueError):
        return "Confira o colaborador e a competência informados.", 400

    arquivo = request.files.get("holerite")
    if not arquivo or not arquivo.filename:
        return "Selecione um arquivo PDF para anexar.", 400

    conteudo = arquivo.read(10 * 1024 * 1024 + 1)
    if len(conteudo) > 10 * 1024 * 1024:
        return "O PDF deve ter no máximo 10 MB.", 413
    if not conteudo.startswith(b"%PDF-"):
        return "O arquivo selecionado não parece ser um PDF válido.", 400

    conexao = conectar()
    colaborador = conexao.execute("""
        SELECT id FROM colaboradores
        WHERE id = ? AND empresa_id = ?
    """, (colaborador_id, empresa_id)).fetchone()
    if colaborador is None:
        conexao.close()
        return "Colaborador não encontrado.", 404

    nome_original = Path(arquivo.filename).name[:180]
    nome_armazenado = f"{uuid4().hex}.pdf"
    pasta_upload = Path(__file__).resolve().parent / "uploads" / "rh_holerites" / str(empresa_id)
    pasta_upload.mkdir(parents=True, exist_ok=True)
    destino = pasta_upload / nome_armazenado

    registro_anterior = conexao.execute("""
        SELECT caminho_arquivo FROM rh_holerites
        WHERE empresa_id = ? AND colaborador_id = ? AND competencia = ?
    """, (empresa_id, colaborador_id, competencia)).fetchone()

    try:
        destino.write_bytes(conteudo)
        conexao.execute("""
            INSERT INTO rh_holerites (
                empresa_id, colaborador_id, competencia, nome_arquivo,
                caminho_arquivo, tamanho_bytes
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(empresa_id, colaborador_id, competencia) DO UPDATE SET
                nome_arquivo = excluded.nome_arquivo,
                caminho_arquivo = excluded.caminho_arquivo,
                tamanho_bytes = excluded.tamanho_bytes,
                enviado_em = CURRENT_TIMESTAMP
        """, (
            empresa_id, colaborador_id, competencia, nome_original,
            str(destino), len(conteudo)
        ))
        conexao.commit()
    except Exception:
        conexao.rollback()
        destino.unlink(missing_ok=True)
        conexao.close()
        raise
    conexao.close()

    if registro_anterior and registro_anterior["caminho_arquivo"]:
        antigo = Path(registro_anterior["caminho_arquivo"])
        if antigo != destino:
            antigo.unlink(missing_ok=True)

    return redirect(url_for("recursos_humanos", secao="pagamentos", mes_pagamentos=competencia))


@app.route("/rh/holerite/<int:holerite_id>")
def rh_visualizar_holerite(holerite_id):
    empresa_id = session["empresa_id"]
    conexao = conectar()
    holerite = conexao.execute("""
        SELECT caminho_arquivo, nome_arquivo FROM rh_holerites
        WHERE id = ? AND empresa_id = ?
    """, (holerite_id, empresa_id)).fetchone()
    conexao.close()
    if holerite is None:
        return "Holerite não encontrado.", 404

    caminho = Path(holerite["caminho_arquivo"]).resolve()
    pasta_permitida = (Path(__file__).resolve().parent / "uploads" / "rh_holerites" / str(empresa_id)).resolve()
    if pasta_permitida not in caminho.parents or not caminho.is_file():
        return "Arquivo do holerite não encontrado.", 404

    return send_file(
        caminho, mimetype="application/pdf", as_attachment=False,
        download_name=holerite["nome_arquivo"],
        conditional=True
    )


@app.route("/rh", methods=["GET", "POST"])
def recursos_humanos():
    from datetime import datetime
    from hmac import compare_digest
    from math import isfinite
    from secrets import token_urlsafe

    empresa_id = session["empresa_id"]
    conexao = conectar()
    secao = request.args.get("secao", "inicio")
    if secao not in ("inicio", "colaboradores", "ponto_beneficios", "comissoes", "pagamentos"):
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
            base_comissao_locacao = request.form.get(
                "base_comissao_locacao", "empresa"
            ).strip()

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
            if base_comissao_locacao not in ("empresa", "individual"):
                conexao.close()
                return "Selecione uma base válida para a comissão de locações.", 400

            configuracao = conexao.execute("""
                SELECT empresa_id FROM rh_configuracoes
                WHERE empresa_id = ?
            """, (empresa_id,)).fetchone()

            if configuracao:
                conexao.execute("""
                    UPDATE rh_configuracoes
                    SET percentual_comissao = ?,
                        base_comissao = ?,
                        percentual_comissao_locacao = ?,
                        base_comissao_locacao = ?
                    WHERE empresa_id = ?
                """, (
                    percentual, base_comissao,
                    percentual_locacao, base_comissao_locacao, empresa_id
                ))
            else:
                conexao.execute("""
                    INSERT INTO rh_configuracoes (
                        empresa_id, percentual_comissao, base_comissao,
                        percentual_comissao_locacao, base_comissao_locacao
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    empresa_id, percentual, base_comissao,
                    percentual_locacao, base_comissao_locacao
                ))

            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="comissoes"))

        if acao == "colaborador":
            from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
            import re

            nome = request.form.get("nome", "").strip()
            usuario_id_texto = request.form.get("usuario_id", "").strip()
            documento = request.form.get("documento", "").strip()
            cpf_numeros = re.sub(r"\D", "", documento)
            cargo = request.form.get("cargo", "").strip()
            data_admissao = request.form.get("data_admissao", "").strip()
            telefone = request.form.get("telefone", "").strip()
            tipo_contratacao = request.form.get("tipo_contratacao", "").strip()
            tipo_contratacao_normalizado = tipo_contratacao.upper()
            campos_pessoais = {
                "nome_social": request.form.get("nome_social", "").strip(),
                "rg": request.form.get("rg", "").strip(),
                "orgao_emissor_rg": request.form.get("orgao_emissor_rg", "").strip(),
                "uf_rg": request.form.get("uf_rg", "").strip().upper(),
                "data_nascimento": request.form.get("data_nascimento", "").strip(),
                "pis_pasep": request.form.get("pis_pasep", "").strip(),
                "ctps_numero": request.form.get("ctps_numero", "").strip(),
                "ctps_serie": request.form.get("ctps_serie", "").strip(),
                "email_corporativo": request.form.get("email_corporativo", "").strip(),
                "email_pessoal": request.form.get("email_pessoal", "").strip(),
                "contato_emergencia_nome": request.form.get("contato_emergencia_nome", "").strip(),
                "contato_emergencia_telefone": request.form.get("contato_emergencia_telefone", "").strip(),
                "cep": request.form.get("cep", "").strip(),
                "logradouro": request.form.get("logradouro", "").strip(),
                "numero_endereco": request.form.get("numero_endereco", "").strip(),
                "complemento": request.form.get("complemento", "").strip(),
                "bairro": request.form.get("bairro", "").strip(),
                "cidade": request.form.get("cidade", "").strip(),
                "uf": request.form.get("uf", "").strip().upper(),
                "matricula": request.form.get("matricula", "").strip(),
                "departamento": request.form.get("departamento", "").strip(),
                "data_desligamento": request.form.get("data_desligamento", "").strip(),
                "status_rh": request.form.get("status_rh", "Ativo").strip(),
                "banco": request.form.get("banco", "").strip(),
                "agencia": request.form.get("agencia", "").strip(),
                "conta": request.form.get("conta", "").strip(),
                "chave_pix": request.form.get("chave_pix", "").strip(),
                "cnpj_pj": request.form.get("cnpj_pj", "").strip(),
            }
            try:
                remuneracao_mensal = converter_valor_monetario_br(request.form.get("remuneracao_mensal", ""))
            except (InvalidOperation, TypeError, ValueError):
                conexao.close()
                return "Informe uma remuneração mensal válida.", 400
            comissionado = 1 if request.form.get("comissionado") == "1" else 0
            comissionado_locacao = (
                1 if request.form.get("comissionado_locacao") == "1" else 0
            )

            if (not nome and not usuario_id_texto) or not cargo:
                conexao.close()
                return "Informe o nome e o cargo do colaborador.", 400
            if len(cpf_numeros) != 11:
                conexao.close()
                return "Informe um CPF válido com 11 números.", 400
            if tipo_contratacao_normalizado not in ("CLT", "PJ", "ESTAGIÁRIO", "TEMPORÁRIO", "SÓCIO"):
                conexao.close()
                return "Selecione um tipo de vínculo válido.", 400
            if campos_pessoais["status_rh"] not in ("Ativo", "Férias", "Afastado", "Desligado"):
                conexao.close()
                return "Selecione uma situação válida para o colaborador.", 400
            if not remuneracao_mensal.is_finite() or remuneracao_mensal < 0:
                conexao.close()
                return "A remuneração mensal deve ser um valor válido e não negativo.", 400
            for campo_data in ("data_nascimento", "data_desligamento"):
                if campos_pessoais[campo_data]:
                    try:
                        date.fromisoformat(campos_pessoais[campo_data])
                    except ValueError:
                        conexao.close()
                        return "Confira as datas pessoais e de desligamento.", 400
            if data_admissao:
                try:
                    date.fromisoformat(data_admissao)
                except ValueError:
                    conexao.close()
                    return "Informe uma data de admissão válida.", 400

            usuario_id = None
            usuario_sistema = None
            if usuario_id_texto:
                if session.get("perfil") != "Proprietario":
                    conexao.close()
                    return "Somente o Proprietário pode vincular um login ao RH.", 403
                try:
                    usuario_id = int(usuario_id_texto)
                except ValueError:
                    conexao.close()
                    return "Selecione um usuário do sistema válido.", 400
                conexao.execute("BEGIN IMMEDIATE")
                usuario_sistema = conexao.execute("""
                    SELECT id, nome FROM usuarios
                    WHERE id = ? AND empresa_id = ? AND ativo = 1
                      AND colaborador_id IS NULL
                """, (usuario_id, empresa_id)).fetchone()
                if usuario_sistema is None:
                    conexao.rollback()
                    conexao.close()
                    return "Este usuário não está disponível para vínculo.", 409
                nome = usuario_sistema["nome"]

            cpf_existente = conexao.execute("""
                SELECT id FROM colaboradores
                WHERE empresa_id = ?
                  AND REPLACE(REPLACE(REPLACE(REPLACE(COALESCE(documento, ''), '.', ''), '-', ''), '/', ''), ' ', '') = ?
                LIMIT 1
            """, (empresa_id, cpf_numeros)).fetchone()
            if cpf_existente:
                conexao.close()
                return "Este CPF já está cadastrado para outro colaborador.", 409

            if campos_pessoais["matricula"]:
                matricula_existente = conexao.execute("""
                    SELECT id FROM colaboradores WHERE empresa_id = ? AND matricula = ?
                """, (empresa_id, campos_pessoais["matricula"])).fetchone()
                if matricula_existente:
                    conexao.close()
                    return "Esta matrícula já está cadastrada.", 409

            cursor_colaborador = conexao.execute("""
                INSERT INTO colaboradores (
                    empresa_id, nome, documento, cargo,
                    data_admissao, telefone, tipo_contratacao,
                    remuneracao_mensal, situacao, comissionado,
                    comissionado_locacao, nome_social, rg, orgao_emissor_rg,
                    uf_rg, data_nascimento, pis_pasep, ctps_numero, ctps_serie,
                    email_corporativo, email_pessoal, contato_emergencia_nome,
                    contato_emergencia_telefone, cep, logradouro, numero_endereco,
                    complemento, bairro, cidade, uf, matricula, departamento,
                    data_desligamento, status_rh, banco, agencia, conta, chave_pix,
                    cnpj_pj
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                empresa_id, nome, documento, cargo, data_admissao or None,
                telefone, tipo_contratacao, float(remuneracao_mensal),
                "Inativo" if campos_pessoais["status_rh"] == "Desligado" else "Ativo",
                comissionado, comissionado_locacao,
                campos_pessoais["nome_social"] or None,
                campos_pessoais["rg"] or None,
                campos_pessoais["orgao_emissor_rg"] or None,
                campos_pessoais["uf_rg"] or None,
                campos_pessoais["data_nascimento"] or None,
                campos_pessoais["pis_pasep"] or None,
                campos_pessoais["ctps_numero"] or None,
                campos_pessoais["ctps_serie"] or None,
                campos_pessoais["email_corporativo"] or None,
                campos_pessoais["email_pessoal"] or None,
                campos_pessoais["contato_emergencia_nome"] or None,
                campos_pessoais["contato_emergencia_telefone"] or None,
                campos_pessoais["cep"] or None,
                campos_pessoais["logradouro"] or None,
                campos_pessoais["numero_endereco"] or None,
                campos_pessoais["complemento"] or None,
                campos_pessoais["bairro"] or None,
                campos_pessoais["cidade"] or None,
                campos_pessoais["uf"] or None,
                campos_pessoais["matricula"] or None,
                campos_pessoais["departamento"] or None,
                campos_pessoais["data_desligamento"] or None,
                campos_pessoais["status_rh"],
                campos_pessoais["banco"] or None,
                campos_pessoais["agencia"] or None,
                campos_pessoais["conta"] or None,
                campos_pessoais["chave_pix"] or None,
                campos_pessoais["cnpj_pj"] or None,
            ))
            if not campos_pessoais["matricula"]:
                matricula_gerada = f"COL-{cursor_colaborador.lastrowid:05d}"
                conexao.execute("""
                    UPDATE colaboradores SET matricula = ?
                    WHERE id = ? AND empresa_id = ?
                """, (matricula_gerada, cursor_colaborador.lastrowid, empresa_id))
            if usuario_id is not None:
                vinculo = conexao.execute("""
                    UPDATE usuarios SET colaborador_id = ?
                    WHERE id = ? AND empresa_id = ? AND colaborador_id IS NULL
                """, (cursor_colaborador.lastrowid, usuario_id, empresa_id))
                if vinculo.rowcount != 1:
                    conexao.rollback()
                    conexao.close()
                    return "Não foi possível vincular o usuário ao cadastro de RH.", 409
            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="colaboradores"))

        if acao == "comissoes_colaborador":
            try:
                colaborador_id = int(request.form.get("colaborador_id", ""))
            except (TypeError, ValueError):
                conexao.close()
                return "Colaborador inválido.", 400

            colaborador_status = conexao.execute("""
                SELECT situacao FROM colaboradores
                WHERE id = ? AND empresa_id = ?
            """, (colaborador_id, empresa_id)).fetchone()
            if colaborador_status is None:
                conexao.close()
                return "Colaborador não encontrado.", 404
            if colaborador_status["situacao"] != "Ativo":
                conexao.close()
                return "Não é permitido alterar comissões de colaborador inativo.", 409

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
                SET situacao = ?, status_rh = ?,
                    data_desligamento = CASE
                        WHEN ? = 'Inativo' THEN COALESCE(data_desligamento, ?)
                        ELSE NULL
                    END
                WHERE id = ? AND empresa_id = ?
            """, (
                situacao,
                "Desligado" if situacao == "Inativo" else "Ativo",
                situacao, date.today().isoformat(), colaborador_id, empresa_id
            ))
            if not atualizado.rowcount:
                conexao.close()
                return "Colaborador não encontrado.", 404

            conexao.commit()
            conexao.close()
            return redirect(url_for("recursos_humanos", secao="colaboradores"))

        if acao == "editar_pagamento_salarial":
            from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

            perfil = session.get("perfil")
            modulos_usuario = set(session.get("modulos", []))
            autorizado = (
                perfil == "Proprietario"
                or ("rh" in modulos_usuario and perfil not in (
                    "Financeiro", "Logistica", "Comercial"
                ))
            )
            if not autorizado:
                conexao.close()
                return "Somente o Proprietário ou o RH pode editar pagamentos salariais.", 403

            try:
                pagamento_id = int(request.form.get("pagamento_id", ""))
                valor = converter_valor_monetario_br(request.form.get("valor_pagamento", ""))
                vencimento = request.form.get("data_vencimento", "").strip()
                datetime.strptime(vencimento, "%Y-%m-%d")
                observacoes = request.form.get("observacoes", "").strip()[:1000]
            except (InvalidOperation, TypeError, ValueError):
                conexao.close()
                return "Confira o valor e a data de vencimento informados.", 400

            if pagamento_id <= 0 or not valor.is_finite() or valor <= 0:
                conexao.close()
                return "O valor do pagamento deve ser maior que zero.", 400

            try:
                conexao.execute("BEGIN IMMEDIATE")
                pagamento = conexao.execute("""
                    SELECT ps.id, ps.competencia, ps.conta_pagar_id,
                           cp.situacao, cp.data_pagamento,
                           c.situacao AS colaborador_situacao
                    FROM rh_pagamentos_salariais AS ps
                    JOIN contas_pagar AS cp
                      ON cp.id = ps.conta_pagar_id
                     AND cp.empresa_id = ps.empresa_id
                    JOIN colaboradores AS c
                      ON c.id = ps.colaborador_id
                     AND c.empresa_id = ps.empresa_id
                    WHERE ps.id = ? AND ps.empresa_id = ?
                """, (pagamento_id, empresa_id)).fetchone()

                if pagamento is None:
                    conexao.rollback()
                    conexao.close()
                    return "Pagamento salarial não encontrado.", 404
                if pagamento["colaborador_situacao"] != "Ativo":
                    conexao.rollback()
                    conexao.close()
                    return "Não é permitido editar pagamento de colaborador inativo.", 409
                if pagamento["situacao"] != "Pendente" or pagamento["data_pagamento"]:
                    conexao.rollback()
                    conexao.close()
                    return "Este pagamento já foi baixado e não pode ser editado.", 409

                conexao.execute("""
                    UPDATE contas_pagar
                    SET valor = ?, data_vencimento = ?, observacoes = ?
                    WHERE id = ? AND empresa_id = ? AND situacao = 'Pendente'
                      AND data_pagamento IS NULL
                """, (
                    float(valor), vencimento,
                    (f"Valor final informado pela contabilidade. {observacoes}").strip(),
                    pagamento["conta_pagar_id"], empresa_id
                ))
                conexao.execute("""
                    UPDATE rh_pagamentos_salariais
                    SET valor = ?, data_vencimento = ?, observacoes = ?
                    WHERE id = ? AND empresa_id = ?
                """, (float(valor), vencimento, observacoes, pagamento_id, empresa_id))
                conexao.commit()
            except Exception:
                conexao.rollback()
                conexao.close()
                raise

            conexao.close()
            return redirect(url_for(
                "recursos_humanos", secao="pagamentos",
                mes_pagamentos=pagamento["competencia"]
            ))

        if acao == "pagamento_salarial":
            from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

            try:
                colaborador_id = int(request.form.get("colaborador_id", ""))
                competencia = request.form.get("competencia", "").strip()
                vencimento = request.form.get("data_vencimento", "").strip()
                datetime.strptime(competencia, "%Y-%m")
                datetime.strptime(vencimento, "%Y-%m-%d")
                valor = converter_valor_monetario_br(request.form.get("valor_pagamento", ""))
            except (InvalidOperation, TypeError, ValueError):
                conexao.close()
                return "Confira o colaborador, a competência, o valor e o vencimento.", 400

            if colaborador_id <= 0 or not valor.is_finite() or valor <= 0:
                conexao.close()
                return "O valor do pagamento deve ser maior que zero.", 400

            conexao.execute("BEGIN IMMEDIATE")
            colaborador = conexao.execute("""
                SELECT id, nome, situacao FROM colaboradores
                WHERE id = ? AND empresa_id = ?
            """, (colaborador_id, empresa_id)).fetchone()
            if colaborador is None:
                conexao.rollback()
                conexao.close()
                return "Colaborador não encontrado.", 404
            if colaborador["situacao"] != "Ativo":
                conexao.rollback()
                conexao.close()
                return "Não é permitido registrar novo pagamento para colaborador inativo.", 409

            existente = conexao.execute("""
                SELECT id FROM rh_pagamentos_salariais
                WHERE empresa_id = ? AND colaborador_id = ?
                  AND competencia = ?
            """, (empresa_id, colaborador_id, competencia)).fetchone()
            if existente:
                conexao.rollback()
                conexao.close()
                return "Já existe um pagamento registrado para este colaborador nesta competência.", 409

            try:
                conta = conexao.execute("""
                    INSERT INTO contas_pagar (
                        empresa_id, descricao, categoria, fornecedor,
                        valor, data_emissao, data_vencimento,
                        situacao, observacoes
                    )
                    VALUES (?, ?, 'Folha de pagamento', ?, ?, ?, ?, 'Pendente', ?)
                """, (
                    empresa_id,
                    f"Pagamento mensal - {colaborador['nome']} - {competencia}",
                    colaborador["nome"], float(valor), date.today().isoformat(),
                    vencimento,
                    (f"Valor final informado pela contabilidade. {request.form.get('observacoes', '').strip()}").strip()
                ))
                conexao.execute("""
                    INSERT INTO rh_pagamentos_salariais (
                        empresa_id, colaborador_id, competencia, valor,
                        data_vencimento, observacoes, conta_pagar_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    empresa_id, colaborador_id, competencia, float(valor),
                    vencimento, request.form.get("observacoes", "").strip(),
                    conta.lastrowid
                ))
                conexao.commit()
            except Exception:
                conexao.rollback()
                conexao.close()
                raise

            conexao.close()
            return redirect(url_for(
                "recursos_humanos", secao="pagamentos",
                mes_pagamentos=competencia
            ))

        if acao == "ponto_enviado":
            try:
                colaborador_id = int(request.form.get("colaborador_id", ""))
                competencia = request.form.get("competencia", "").strip()
                datetime.strptime(competencia, "%Y-%m")
            except (TypeError, ValueError):
                conexao.close()
                return "Confira o colaborador e a competência informados.", 400

            registro_ponto = conexao.execute("""
                SELECT id FROM rh_ponto
                WHERE empresa_id = ? AND colaborador_id = ? AND competencia = ?
            """, (empresa_id, colaborador_id, competencia)).fetchone()
            if registro_ponto is None:
                conexao.close()
                return "Registre o resumo do ponto antes de marcar o envio.", 409

            conexao.execute("""
                UPDATE rh_ponto
                SET enviado_escritorio_em = COALESCE(
                    enviado_escritorio_em, CURRENT_TIMESTAMP
                )
                WHERE id = ? AND empresa_id = ?
            """, (registro_ponto["id"], empresa_id))
            conexao.commit()
            conexao.close()
            return redirect(url_for(
                "recursos_humanos", secao="pagamentos",
                mes_pagamentos=competencia
            ))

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
                vale_transporte = converter_valor_monetario_br(
                    request.form.get("vale_transporte", "0")
                )
                vale_alimentacao = converter_valor_monetario_br(
                    request.form.get("vale_alimentacao", "0")
                )
            except (TypeError, ValueError):
                conexao.close()
                return "Confira o colaborador, o mês e os valores dos benefícios.", 400

            if (
                colaborador_id <= 0
                or not vale_transporte.is_finite()
                or not vale_alimentacao.is_finite()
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
                    != round(float(vale_transporte), 2)
                ):
                    conexao.close()
                    return "O vale-transporte deste mês já foi lançado e não pode ser alterado.", 409
                if (
                    "Vale-alimentação" in tipos_bloqueados
                    and round(float(existente["vale_alimentacao"]), 2)
                    != round(float(vale_alimentacao), 2)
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
                    float(vale_transporte), float(vale_alimentacao), observacoes,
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
                    float(vale_transporte), float(vale_alimentacao), observacoes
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

    usuarios_para_vincular = []
    if session.get("perfil") == "Proprietario":
        usuarios_para_vincular = conexao.execute("""
            SELECT id, nome FROM usuarios
            WHERE empresa_id = ? AND ativo = 1
              AND colaborador_id IS NULL AND perfil != 'Proprietario'
            ORDER BY nome
        """, (empresa_id,)).fetchall()

    configuracao = conexao.execute("""
        SELECT percentual_comissao, base_comissao,
               percentual_comissao_locacao, base_comissao_locacao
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
    base_comissao_locacao = (
        configuracao["base_comissao_locacao"]
        if configuracao else "empresa"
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
                   ELSE 'Locações'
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
                   ELSE 'Locações'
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

    mes_pagamentos = request.args.get(
        "mes_pagamentos", date.today().strftime("%Y-%m")
    )
    try:
        datetime.strptime(mes_pagamentos, "%Y-%m")
    except ValueError:
        mes_pagamentos = date.today().strftime("%Y-%m")

    pagamentos_salariais = conexao.execute("""
        SELECT p.*, c.nome AS colaborador_nome,
               c.situacao AS colaborador_situacao,
               cp.valor AS valor_conta,
               cp.data_vencimento AS vencimento_conta,
               cp.criado_em AS data_cadastro_conta,
               cp.situacao AS situacao_pagamento
        FROM rh_pagamentos_salariais AS p
        JOIN colaboradores AS c
          ON c.id = p.colaborador_id AND c.empresa_id = p.empresa_id
        JOIN contas_pagar AS cp
          ON cp.id = p.conta_pagar_id AND cp.empresa_id = p.empresa_id
        WHERE p.empresa_id = ? AND p.competencia = ?
        ORDER BY c.nome
    """, (empresa_id, mes_pagamentos)).fetchall()
    total_pagamentos_salariais = sum(
        pagamento["valor_conta"] for pagamento in pagamentos_salariais
    )

    acompanhamento_rh_mensal = conexao.execute("""
        SELECT c.id AS colaborador_id, c.nome AS colaborador_nome,
               p.id AS ponto_id,
               p.enviado_escritorio_em,
               h.id AS holerite_id, h.nome_arquivo AS holerite_nome,
               h.enviado_em AS holerite_enviado_em,
               ps.id AS pagamento_id,
               cp.situacao AS situacao_pagamento,
               cp.data_vencimento AS vencimento_pagamento,
               cp.data_pagamento AS data_pagamento,
               cp.valor AS valor_pagamento
        FROM colaboradores AS c
        LEFT JOIN rh_ponto AS p
          ON p.empresa_id = c.empresa_id
          AND p.colaborador_id = c.id
          AND p.competencia = ?
        LEFT JOIN rh_holerites AS h
          ON h.empresa_id = c.empresa_id
          AND h.colaborador_id = c.id
          AND h.competencia = ?
        LEFT JOIN rh_pagamentos_salariais AS ps
          ON ps.empresa_id = c.empresa_id
          AND ps.colaborador_id = c.id
          AND ps.competencia = ?
        LEFT JOIN contas_pagar AS cp
          ON cp.id = ps.conta_pagar_id AND cp.empresa_id = ps.empresa_id
        WHERE c.empresa_id = ?
          AND (c.situacao = 'Ativo' OR p.id IS NOT NULL
               OR h.id IS NOT NULL OR ps.id IS NOT NULL)
        ORDER BY c.nome
    """, (
        mes_pagamentos, mes_pagamentos, mes_pagamentos, empresa_id
    )).fetchall()

    holerites_mes = conexao.execute("""
        SELECT h.id, h.competencia, h.nome_arquivo, h.enviado_em,
               c.nome AS colaborador_nome
        FROM rh_holerites AS h
        JOIN colaboradores AS c
          ON c.id = h.colaborador_id AND c.empresa_id = h.empresa_id
        WHERE h.empresa_id = ? AND h.competencia = ?
        ORDER BY c.nome
    """, (empresa_id, mes_pagamentos)).fetchall()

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

    resumo_rh_mensal = conexao.execute("""
        SELECT c.id, c.nome, c.situacao, c.tipo_contratacao,
               c.remuneracao_mensal,
               CASE WHEN p.id IS NULL THEN 'Pendente' ELSE 'Registrado' END
                   AS situacao_ponto,
               CASE WHEN b.id IS NULL THEN 'Pendente' ELSE 'Registrado' END
                   AS situacao_beneficios,
               cp_salario.valor AS valor_salario_informado,
               cp_salario.situacao AS situacao_salario,
               COALESCE(p.horas_normais, 0) AS horas_normais,
               COALESCE(p.horas_extras, 0) AS horas_extras,
               COALESCE(p.faltas_horas, 0) AS faltas_horas,
               COALESCE(p.atrasos_minutos, 0) AS atrasos_minutos,
               COALESCE(b.vale_transporte, 0) AS vale_transporte,
               COALESCE(b.vale_alimentacao, 0) AS vale_alimentacao,
               COALESCE(cm.comissao_vendas, 0) AS comissao_vendas,
               COALESCE(cm.comissao_locacoes, 0) AS comissao_locacoes,
               COALESCE(cm.comissao_vendas, 0)
                 + COALESCE(cm.comissao_locacoes, 0) AS total_comissoes
        FROM colaboradores AS c
        LEFT JOIN rh_ponto AS p
          ON p.empresa_id = c.empresa_id
          AND p.colaborador_id = c.id
          AND p.competencia = ?
        LEFT JOIN rh_beneficios AS b
          ON b.empresa_id = c.empresa_id
          AND b.colaborador_id = c.id
          AND b.competencia = ?
        LEFT JOIN rh_pagamentos_salariais AS ps
          ON ps.empresa_id = c.empresa_id
          AND ps.colaborador_id = c.id
          AND ps.competencia = ?
        LEFT JOIN contas_pagar AS cp_salario
          ON cp_salario.id = ps.conta_pagar_id
          AND cp_salario.empresa_id = ps.empresa_id
        LEFT JOIN (
            SELECT colaborador_id,
                   SUM(CASE WHEN origem = 'vendas'
                       THEN valor ELSE 0 END) AS comissao_vendas,
                   SUM(CASE WHEN origem = 'locacoes'
                       THEN valor ELSE 0 END) AS comissao_locacoes
            FROM (
                SELECT colaborador_id, 'vendas' AS origem, valor
                FROM comissoes
                WHERE empresa_id = ? AND competencia = ?
                UNION ALL
                SELECT colaborador_id,
                       CASE WHEN origem = 'vendas_empresa'
                           THEN 'vendas' ELSE 'locacoes' END AS origem,
                       valor
                FROM rh_comissoes_itens
                WHERE empresa_id = ? AND competencia = ?
            ) AS itens_comissao
            GROUP BY colaborador_id
        ) AS cm ON cm.colaborador_id = c.id
        WHERE c.empresa_id = ?
          AND (c.situacao = 'Ativo' OR p.id IS NOT NULL
               OR b.id IS NOT NULL OR ps.id IS NOT NULL
               OR cm.colaborador_id IS NOT NULL)
        ORDER BY c.nome
    """, (
        mes_beneficios, mes_beneficios, mes_beneficios,
        empresa_id, mes_beneficios,
        empresa_id, mes_beneficios,
        empresa_id
    )).fetchall()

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
        usuarios_para_vincular=usuarios_para_vincular,
        usuario_vincular_id=request.args.get("usuario_id", type=int),
        registros_ponto=registros_ponto,
        beneficios=beneficios,
        resumo_rh_mensal=resumo_rh_mensal,
        mes_beneficios=mes_beneficios,
        totais_beneficios=totais_beneficios,
        totais_beneficios_pendentes=totais_beneficios_pendentes,
        lancamentos_legados=lancamentos_legados,
        tipos_lancados_legados=tipos_lancados_legados,
        comissoes=comissoes,
        comissoes_pendentes=comissoes_pendentes,
        fechamentos_comissoes=fechamentos_comissoes,
        mes_pagamentos=mes_pagamentos,
        pagamentos_salariais=pagamentos_salariais,
        total_pagamentos_salariais=total_pagamentos_salariais,
        holerites_mes=holerites_mes,
        acompanhamento_rh_mensal=acompanhamento_rh_mensal,
        percentual_comissao=percentual_comissao,
        base_comissao=base_comissao,
        percentual_comissao_locacao=percentual_comissao_locacao,
        base_comissao_locacao=base_comissao_locacao,
        mes_atual=date.today().strftime("%Y-%m"),
        csrf_token=session["csrf_rh"],
        secao=secao
    )


@app.route("/rh/acessos/editar/<int:usuario_id>")
def rh_acessos_editar(usuario_id):
    bloqueio = exigir_proprietario()
    if bloqueio:
        return bloqueio
    return redirect(url_for("rh_acessos", editar=usuario_id))


@app.route("/rh/acessos", methods=["GET", "POST"])
def rh_acessos():
    bloqueio = exigir_proprietario()
    if bloqueio:
        return bloqueio

    from hmac import compare_digest
    empresa_id = session["empresa_id"]
    token = session.get("csrf_rh", "")
    conexao = conectar()

    if request.method == "POST":
        token_enviado = request.form.get("csrf_token", "")
        if not token or not token_enviado or not compare_digest(token, token_enviado):
            conexao.close()
            return "Solicitação não autorizada.", 403

        acao = request.form.get("acao", "")
        modulos_validos = set(MODULOS_ACESSO)
        modulos = set(request.form.getlist("modulos"))
        if not modulos.issubset(modulos_validos):
            conexao.close()
            return "A lista de áreas selecionadas é inválida.", 400

        if acao == "criar_acesso":
            nome = request.form.get("nome", "").strip()
            email = request.form.get("email", "").strip().lower()
            senha = request.form.get("senha", "")
            if not nome or len(nome) > 120:
                conexao.close()
                return "Informe o nome do usuário, com até 120 caracteres.", 400
            if "@" not in email or len(email) > 254:
                conexao.close()
                return "Informe um e-mail válido para o login.", 400
            if len(senha) < 10:
                conexao.close()
                return "A senha inicial precisa ter pelo menos 10 caracteres.", 400
            if not modulos:
                conexao.close()
                return "Marque pelo menos uma área para liberar.", 400

            horario_restrito = request.form.get("horario_restrito") == "1"
            dias_semana = request.form.getlist("dias_semana")
            hora_inicio = request.form.get("hora_inicio", "").strip()
            hora_fim = request.form.get("hora_fim", "").strip()
            try:
                dias_semana = {int(dia) for dia in dias_semana}
            except (TypeError, ValueError):
                conexao.close()
                return "Selecione dias da semana válidos.", 400
            if horario_restrito:
                if not dias_semana or not dias_semana.issubset(set(range(1, 8))):
                    conexao.close()
                    return "Selecione ao menos um dia válido para o acesso.", 400
                try:
                    inicio = datetime.strptime(hora_inicio, "%H:%M").time()
                    fim = datetime.strptime(hora_fim, "%H:%M").time()
                except ValueError:
                    conexao.close()
                    return "Informe horários válidos para o acesso.", 400
                if fim <= inicio:
                    conexao.close()
                    return "O horário final deve ser posterior ao horário inicial.", 400

            try:
                cursor = conexao.execute("""
                    INSERT INTO usuarios (
                        empresa_id, nome, email, senha_hash, perfil,
                        ativo, colaborador_id, acesso_personalizado,
                        deve_alterar_senha
                    ) VALUES (?, ?, ?, ?, 'Comercial', 1, NULL, 1, 1)
                """, (
                    empresa_id, nome, email,
                    generate_password_hash(senha)
                ))
            except Exception:
                conexao.rollback()
                conexao.close()
                return "Não foi possível criar o login. Confira se o e-mail já está em uso.", 409
            conexao.executemany("""
                INSERT INTO usuario_acessos (usuario_id, modulo)
                VALUES (?, ?)
            """, [(cursor.lastrowid, modulo) for modulo in sorted(modulos)])
            if horario_restrito:
                conexao.executemany("""
                    INSERT INTO usuario_horarios
                        (usuario_id, dia_semana, hora_inicio, hora_fim)
                    VALUES (?, ?, ?, ?)
                """, [
                    (cursor.lastrowid, dia, hora_inicio, hora_fim)
                    for dia in sorted(dias_semana)
                ])
            conexao.commit()
            conexao.close()
            return redirect(url_for("rh_acessos"))

        if acao == "atualizar_acesso":
            try:
                usuario_id = int(request.form.get("usuario_id", ""))
            except (TypeError, ValueError):
                conexao.close()
                return "Login inválido.", 400
            usuario = conexao.execute("""
                SELECT id, colaborador_id FROM usuarios
                WHERE id = ? AND empresa_id = ? AND perfil != 'Proprietario'
            """, (usuario_id, empresa_id)).fetchone()
            if not usuario:
                conexao.close()
                return "Login de usuário não encontrado.", 404
            if not modulos:
                conexao.close()
                return "Marque pelo menos uma área para liberar.", 400

            nome_usuario = (
                request.form.get("nome_usuario") or request.form.get("nome", "")
            ).strip()
            if not nome_usuario or len(nome_usuario) > 120:
                conexao.close()
                return "Informe o nome do colaborador, com até 120 caracteres.", 400
            nova_senha = request.form.get("nova_senha", "")
            if nova_senha and len(nova_senha) < 10:
                conexao.close()
                return "A nova senha precisa ter pelo menos 10 caracteres.", 400

            horario_restrito = request.form.get("horario_restrito") == "1"
            dias_semana = request.form.getlist("dias_semana")
            hora_inicio = request.form.get("hora_inicio", "").strip()
            hora_fim = request.form.get("hora_fim", "").strip()
            try:
                dias_semana = {int(dia) for dia in dias_semana}
            except (TypeError, ValueError):
                conexao.close()
                return "Selecione dias da semana válidos.", 400
            if horario_restrito:
                if not dias_semana or not dias_semana.issubset(set(range(1, 8))):
                    conexao.close()
                    return "Selecione ao menos um dia válido para o acesso.", 400
                try:
                    inicio = datetime.strptime(hora_inicio, "%H:%M").time()
                    fim = datetime.strptime(hora_fim, "%H:%M").time()
                except ValueError:
                    conexao.close()
                    return "Informe horários válidos para o acesso.", 400
                if fim <= inicio:
                    conexao.close()
                    return "O horário final deve ser posterior ao horário inicial.", 400

            conexao.execute("DELETE FROM usuario_acessos WHERE usuario_id = ?", (usuario_id,))
            conexao.executemany("""
                INSERT INTO usuario_acessos (usuario_id, modulo)
                VALUES (?, ?)
            """, [(usuario_id, modulo) for modulo in sorted(modulos)])
            conexao.execute("""
                UPDATE usuarios SET nome = ?, acesso_personalizado = 1
                WHERE id = ? AND empresa_id = ?
            """, (nome_usuario, usuario_id, empresa_id))
            if nova_senha:
                conexao.execute("""
                    UPDATE usuarios SET senha_hash = ?, deve_alterar_senha = 1
                    WHERE id = ? AND empresa_id = ?
                """, (
                    generate_password_hash(nova_senha), usuario_id, empresa_id
                ))
                agora_texto = agora_sgf().isoformat(timespec="seconds")
                conexao.execute("""
                    UPDATE usuario_sessoes
                    SET fim_em = ?, motivo_fim = 'Senha redefinida pelo administrador'
                    WHERE usuario_id = ? AND fim_em IS NULL
                """, (agora_texto, usuario_id))
            if usuario["colaborador_id"]:
                conexao.execute("""
                    UPDATE colaboradores SET nome = ?
                    WHERE id = ? AND empresa_id = ?
                """, (nome_usuario, usuario["colaborador_id"], empresa_id))
            conexao.execute(
                "DELETE FROM usuario_horarios WHERE usuario_id = ?",
                (usuario_id,)
            )
            if horario_restrito:
                conexao.executemany("""
                    INSERT INTO usuario_horarios
                        (usuario_id, dia_semana, hora_inicio, hora_fim)
                    VALUES (?, ?, ?, ?)
                """, [
                    (usuario_id, dia, hora_inicio, hora_fim)
                    for dia in sorted(dias_semana)
                ])
            conexao.commit()
            conexao.close()
            return redirect(url_for("rh_acessos"))

        if acao in ("alternar_status", "excluir_acesso"):
            try:
                usuario_id = int(request.form.get("usuario_id", ""))
            except (TypeError, ValueError):
                conexao.close()
                return "Login inválido.", 400
            usuario = conexao.execute("""
                SELECT id, ativo, perfil, acesso_personalizado FROM usuarios
                WHERE id = ? AND empresa_id = ? AND perfil != 'Proprietario'
            """, (usuario_id, empresa_id)).fetchone()
            if not usuario:
                conexao.close()
                return "Login de usuário não encontrado.", 404

            if acao == "alternar_status":
                novo_status = 0 if usuario["ativo"] else 1
                if novo_status:
                    if usuario["acesso_personalizado"]:
                        possui_acesso = conexao.execute("""
                            SELECT 1 FROM usuario_acessos
                            WHERE usuario_id = ? LIMIT 1
                        """, (usuario_id,)).fetchone()
                    else:
                        possui_acesso = bool(modulos_do_perfil(usuario["perfil"]))
                    if not possui_acesso:
                        conexao.close()
                        return "Antes de ativar, libere pelo menos uma área para este login.", 400
                conexao.execute("""
                    UPDATE usuarios SET ativo = ?
                    WHERE id = ? AND empresa_id = ?
                """, (novo_status, usuario_id, empresa_id))
                if not novo_status:
                    agora_texto = agora_sgf().isoformat(timespec="seconds")
                    conexao.execute("""
                        UPDATE usuario_sessoes
                        SET fim_em = ?, motivo_fim = 'Login inativado pelo administrador'
                        WHERE usuario_id = ? AND fim_em IS NULL
                    """, (agora_texto, usuario_id))
                conexao.commit()
                conexao.close()
                return redirect(url_for("rh_acessos"))

            conexao.execute(
                "DELETE FROM usuario_acessos WHERE usuario_id = ?",
                (usuario_id,)
            )
            conexao.execute(
                "DELETE FROM usuario_horarios WHERE usuario_id = ?",
                (usuario_id,)
            )
            agora_texto = agora_sgf().isoformat(timespec="seconds")
            conexao.execute("""
                UPDATE usuario_sessoes
                SET fim_em = ?, motivo_fim = 'Login excluído pelo administrador'
                WHERE usuario_id = ? AND fim_em IS NULL
            """, (agora_texto, usuario_id))
            conexao.execute("""
                DELETE FROM usuarios
                WHERE id = ? AND empresa_id = ? AND perfil != 'Proprietario'
            """, (usuario_id, empresa_id))
            conexao.commit()
            conexao.close()
            return redirect(url_for("rh_acessos"))

        conexao.close()
        return "Ação de acesso inválida.", 400

    contas = conexao.execute("""
        SELECT u.id, u.nome, u.email, u.ativo, u.colaborador_id,
               u.perfil, u.acesso_personalizado,
               c.situacao AS situacao_colaborador
        FROM usuarios AS u
        LEFT JOIN colaboradores AS c
          ON c.id = u.colaborador_id AND c.empresa_id = u.empresa_id
        WHERE u.empresa_id = ? AND u.perfil != 'Proprietario'
        ORDER BY u.nome
    """, (empresa_id,)).fetchall()
    acessos_por_usuario = {}
    horarios_por_usuario = {}
    for conta in contas:
        horarios_conta = conexao.execute("""
            SELECT dia_semana, hora_inicio, hora_fim
            FROM usuario_horarios
            WHERE usuario_id = ?
            ORDER BY dia_semana
        """, (conta["id"],)).fetchall()
        if not horarios_conta:
            horarios_por_usuario[conta["id"]] = "Sem restrição"
        else:
            dias = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
            grupos_horarios = {}
            for horario in horarios_conta:
                faixa = f"{horario['hora_inicio']}–{horario['hora_fim']}"
                grupos_horarios.setdefault(faixa, []).append(
                    dias[horario["dia_semana"] - 1]
                )
            horarios_por_usuario[conta["id"]] = "; ".join(
                f"{', '.join(dias_grupo)}: {faixa}"
                for faixa, dias_grupo in grupos_horarios.items()
            )
        if conta["acesso_personalizado"]:
            acessos_por_usuario[conta["id"]] = sorted(normalizar_modulos_acesso([
                linha["modulo"] for linha in conexao.execute("""
                    SELECT modulo FROM usuario_acessos WHERE usuario_id = ?
                """, (conta["id"],)).fetchall()
            ]))
        else:
            acessos_por_usuario[conta["id"]] = sorted(
                modulos_do_perfil(conta["perfil"])
            )

    usuario_editar = None
    acessos_editar = set()
    dias_editar = set()
    horarios_editar = []
    editar_id = request.args.get("editar", type=int)
    if editar_id:
        usuario_editar = conexao.execute("""
            SELECT id, nome, email, perfil, acesso_personalizado, ativo,
                   colaborador_id
            FROM usuarios
            WHERE id = ? AND empresa_id = ? AND perfil != 'Proprietario'
        """, (editar_id, empresa_id)).fetchone()
        if usuario_editar:
            if usuario_editar["acesso_personalizado"]:
                acessos_editar = normalizar_modulos_acesso({
                    linha["modulo"] for linha in conexao.execute("""
                        SELECT modulo FROM usuario_acessos WHERE usuario_id = ?
                    """, (editar_id,)).fetchall()
                })
            else:
                acessos_editar = modulos_do_perfil(usuario_editar["perfil"])
            horarios_editar = conexao.execute("""
                SELECT dia_semana, hora_inicio, hora_fim
                FROM usuario_horarios WHERE usuario_id = ?
                ORDER BY dia_semana
            """, (editar_id,)).fetchall()
            dias_editar = {linha["dia_semana"] for linha in horarios_editar}

    data_acesso = request.args.get("data_acesso", "").strip()
    try:
        datetime.strptime(data_acesso, "%Y-%m-%d")
    except ValueError:
        data_acesso = ""
    ordenacao_pedida = request.args.get("ordenar", "inicio_em")
    colunas_ordenacao = {
        "usuario_nome": "usuario_nome COLLATE NOCASE",
        "inicio_em": "inicio_em",
        "fim_em": "COALESCE(fim_em, ultima_atividade)",
    }
    ordenar = ordenacao_pedida if ordenacao_pedida in colunas_ordenacao else "inicio_em"
    direcao = "ASC" if request.args.get("direcao", "desc").lower() == "asc" else "DESC"
    pagina = max(1, request.args.get("pagina", 1, type=int))
    por_pagina = 15
    filtro_sql = "empresa_id = ?"
    parametros_filtro = [empresa_id]
    if data_acesso:
        filtro_sql += " AND substr(inicio_em, 1, 10) = ?"
        parametros_filtro.append(data_acesso)
    total_historico = conexao.execute(
        f"SELECT COUNT(*) FROM usuario_sessoes WHERE {filtro_sql}",
        parametros_filtro,
    ).fetchone()[0]
    total_paginas = max(1, (total_historico + por_pagina - 1) // por_pagina)
    pagina = min(pagina, total_paginas)
    historico_sessoes = conexao.execute(f"""
        SELECT usuario_nome, inicio_em, ultima_atividade, fim_em, motivo_fim
        FROM usuario_sessoes
        WHERE {filtro_sql}
        ORDER BY {colunas_ordenacao[ordenar]} {direcao}, id DESC
        LIMIT ? OFFSET ?
    """, (*parametros_filtro, por_pagina, (pagina - 1) * por_pagina)).fetchall()
    conexao.close()

    if not token:
        from secrets import token_urlsafe
        token = token_urlsafe(32)
        session["csrf_rh"] = token
    return render_template(
        "rh_acessos.html",
        modulos_acesso=MODULOS_ACESSO,
        contas=contas,
        acessos_por_usuario=acessos_por_usuario,
        horarios_por_usuario=horarios_por_usuario,
        usuario_editar=usuario_editar,
        acessos_editar=acessos_editar,
        dias_editar=dias_editar,
        horario_restrito_edicao=bool(horarios_editar),
        hora_inicio_edicao=horarios_editar[0]["hora_inicio"] if horarios_editar else "08:00",
        hora_fim_edicao=horarios_editar[0]["hora_fim"] if horarios_editar else "18:00",
        historico_sessoes=historico_sessoes,
        data_acesso=data_acesso,
        pagina_historico=pagina,
        total_paginas_historico=total_paginas,
        total_historico=total_historico,
        ordenar_historico=ordenar,
        direcao_historico=direcao.lower(),
        csrf_token=token,
    )


@app.route("/estoque-consulta")
def estoque_consulta():
    conexao = conectar()
    produtos = conexao.execute("""
        SELECT codigo, nome, descricao, categoria, quantidade_estoque,
               estoque_minimo
        FROM produtos
        WHERE empresa_id = ?
        ORDER BY nome
    """, (session["empresa_id"],)).fetchall()
    conexao.close()
    return render_template("estoque_consulta.html", produtos=produtos)


@app.route("/rh/colaboradores/<int:id>/visualizar", methods=["GET"])
def visualizar_colaborador(id):
    empresa_id = session.get("empresa_id")
    if not empresa_id:
        return redirect(url_for("login"))

    conexao = conectar()
    colaborador = conexao.execute("""
        SELECT * FROM colaboradores
        WHERE id = ? AND empresa_id = ?
    """, (id, empresa_id)).fetchone()
    conexao.close()

    if colaborador is None:
        return "Colaborador não encontrado.", 404
    if colaborador["situacao"] != "Inativo":
        return "A consulta somente leitura está disponível para colaboradores inativos.", 403

    return render_template("visualizar_colaborador.html", colaborador=colaborador)


@app.route("/rh/colaboradores/<int:id>/editar", methods=["GET", "POST"])
def editar_colaborador(id):
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    from hmac import compare_digest
    import re

    empresa_id = session["empresa_id"]
    conexao = conectar()
    colaborador = conexao.execute("""
        SELECT * FROM colaboradores
        WHERE id = ? AND empresa_id = ?
    """, (id, empresa_id)).fetchone()

    if colaborador is None:
        conexao.close()
        return "Colaborador não encontrado.", 404

    if colaborador["situacao"] != "Ativo":
        conexao.close()
        return "Colaborador inativo. Os dados estão disponíveis somente para consulta.", 409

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
        cpf_numeros = re.sub(r"\D", "", documento)
        cargo = request.form.get("cargo", "").strip()
        data_admissao = request.form.get("data_admissao", "").strip()
        telefone = request.form.get("telefone", "").strip()
        tipo_contratacao = request.form.get("tipo_contratacao", "").strip()
        status_rh = request.form.get("status_rh", "").strip()
        campos_pessoais = {
            "nome_social": request.form.get("nome_social", "").strip(),
            "rg": request.form.get("rg", "").strip(),
            "orgao_emissor_rg": request.form.get("orgao_emissor_rg", "").strip(),
            "uf_rg": request.form.get("uf_rg", "").strip().upper(),
            "data_nascimento": request.form.get("data_nascimento", "").strip(),
            "pis_pasep": request.form.get("pis_pasep", "").strip(),
            "ctps_numero": request.form.get("ctps_numero", "").strip(),
            "ctps_serie": request.form.get("ctps_serie", "").strip(),
            "email_corporativo": request.form.get("email_corporativo", "").strip(),
            "email_pessoal": request.form.get("email_pessoal", "").strip(),
            "contato_emergencia_nome": request.form.get("contato_emergencia_nome", "").strip(),
            "contato_emergencia_telefone": request.form.get("contato_emergencia_telefone", "").strip(),
            "cep": request.form.get("cep", "").strip(),
            "logradouro": request.form.get("logradouro", "").strip(),
            "numero_endereco": request.form.get("numero_endereco", "").strip(),
            "complemento": request.form.get("complemento", "").strip(),
            "bairro": request.form.get("bairro", "").strip(),
            "cidade": request.form.get("cidade", "").strip(),
            "uf": request.form.get("uf", "").strip().upper(),
            "matricula": request.form.get("matricula", "").strip(),
            "departamento": request.form.get("departamento", "").strip(),
            "data_desligamento": request.form.get("data_desligamento", "").strip(),
            "banco": request.form.get("banco", "").strip(),
            "agencia": request.form.get("agencia", "").strip(),
            "conta": request.form.get("conta", "").strip(),
            "chave_pix": request.form.get("chave_pix", "").strip(),
            "cnpj_pj": request.form.get("cnpj_pj", "").strip(),
        }
        try:
            remuneracao_mensal = converter_valor_monetario_br(request.form.get("remuneracao_mensal", ""))
        except (InvalidOperation, TypeError, ValueError):
            conexao.close()
            return "Informe uma remuneração mensal válida.", 400

        if not nome or not cargo:
            conexao.close()
            return "Informe o nome e o cargo do colaborador.", 400
        if len(cpf_numeros) != 11:
            conexao.close()
            return "Informe um CPF válido com 11 números.", 400
        if tipo_contratacao.upper() not in ("CLT", "PJ", "ESTAGIÁRIO", "TEMPORÁRIO", "SÓCIO"):
            conexao.close()
            return "Selecione um tipo de vínculo válido.", 400
        if status_rh not in ("Ativo", "Férias", "Afastado", "Desligado"):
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

        for campo_data in ("data_nascimento", "data_desligamento"):
            if campos_pessoais[campo_data]:
                try:
                    date.fromisoformat(campos_pessoais[campo_data])
                except ValueError:
                    conexao.close()
                    return "Confira a data de nascimento e a data de desligamento.", 400

        cpf_existente = conexao.execute("""
            SELECT id FROM colaboradores
            WHERE empresa_id = ? AND id != ?
              AND REPLACE(REPLACE(REPLACE(REPLACE(COALESCE(documento, ''), '.', ''), '-', ''), '/', ''), ' ', '') = ?
            LIMIT 1
        """, (empresa_id, id, cpf_numeros)).fetchone()
        if cpf_existente:
            conexao.close()
            return "Este CPF já está cadastrado para outro colaborador.", 409
        if campos_pessoais["matricula"]:
            matricula_existente = conexao.execute("""
                SELECT id FROM colaboradores
                WHERE empresa_id = ? AND matricula = ? AND id != ?
            """, (empresa_id, campos_pessoais["matricula"], id)).fetchone()
            if matricula_existente:
                conexao.close()
                return "Esta matrícula já está cadastrada.", 409

        situacao = "Inativo" if status_rh == "Desligado" else "Ativo"
        if status_rh == "Desligado" and not campos_pessoais["data_desligamento"]:
            campos_pessoais["data_desligamento"] = date.today().isoformat()
        elif status_rh != "Desligado":
            campos_pessoais["data_desligamento"] = ""

        conexao.execute("""
            UPDATE colaboradores
            SET nome = ?, documento = ?, cargo = ?, data_admissao = ?,
                telefone = ?, tipo_contratacao = ?, remuneracao_mensal = ?,
                comissionado = ?, comissionado_locacao = ?, situacao = ?,
                nome_social = ?, rg = ?, orgao_emissor_rg = ?, uf_rg = ?,
                data_nascimento = ?, pis_pasep = ?, ctps_numero = ?, ctps_serie = ?,
                email_corporativo = ?, email_pessoal = ?,
                contato_emergencia_nome = ?, contato_emergencia_telefone = ?,
                cep = ?, logradouro = ?, numero_endereco = ?, complemento = ?,
                bairro = ?, cidade = ?, uf = ?, matricula = ?, departamento = ?,
                data_desligamento = ?, status_rh = ?, banco = ?, agencia = ?,
                conta = ?, chave_pix = ?, cnpj_pj = ?
            WHERE id = ? AND empresa_id = ?
        """, (
            nome, documento or None, cargo, data_admissao or None,
            telefone or None, tipo_contratacao, float(remuneracao_mensal),
            1 if request.form.get("comissionado") == "1" else 0,
            1 if request.form.get("comissionado_locacao") == "1" else 0,
            situacao,
            campos_pessoais["nome_social"] or None,
            campos_pessoais["rg"] or None,
            campos_pessoais["orgao_emissor_rg"] or None,
            campos_pessoais["uf_rg"] or None,
            campos_pessoais["data_nascimento"] or None,
            campos_pessoais["pis_pasep"] or None,
            campos_pessoais["ctps_numero"] or None,
            campos_pessoais["ctps_serie"] or None,
            campos_pessoais["email_corporativo"] or None,
            campos_pessoais["email_pessoal"] or None,
            campos_pessoais["contato_emergencia_nome"] or None,
            campos_pessoais["contato_emergencia_telefone"] or None,
            campos_pessoais["cep"] or None,
            campos_pessoais["logradouro"] or None,
            campos_pessoais["numero_endereco"] or None,
            campos_pessoais["complemento"] or None,
            campos_pessoais["bairro"] or None,
            campos_pessoais["cidade"] or None,
            campos_pessoais["uf"] or None,
            campos_pessoais["matricula"] or None,
            campos_pessoais["departamento"] or None,
            campos_pessoais["data_desligamento"] or None,
            status_rh,
            campos_pessoais["banco"] or None,
            campos_pessoais["agencia"] or None,
            campos_pessoais["conta"] or None,
            campos_pessoais["chave_pix"] or None,
            campos_pessoais["cnpj_pj"] or None,
            id, empresa_id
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
    if not pode_ver_todos_os_setores_comerciais():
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


@app.route("/painel-comercial-tv")
def painel_comercial_tv():
    if (
        session.get("perfil") != "Proprietario"
        and "painel_tv" not in session.get("modulos", [])
    ):
        return "Este login não tem acesso ao painel de TV Comercial.", 403
    return render_template(
        "painel_comercial_tv.html",
        mes_atual=date.today().strftime("%Y-%m"),
    )


@app.route("/api/painel-comercial-tv")
def api_painel_comercial_tv():
    if (
        session.get("perfil") != "Proprietario"
        and "painel_tv" not in session.get("modulos", [])
    ):
        return jsonify(erro="Este login não tem acesso ao painel de TV Comercial."), 403
    mes_selecionado = request.args.get("mes", date.today().strftime("%Y-%m"))
    try:
        referencia = datetime.strptime(mes_selecionado, "%Y-%m").date()
    except ValueError:
        return jsonify(erro="Mês inválido."), 400

    empresa_id = session.get("empresa_id")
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
        metas = conexao.execute("""
            SELECT vendas_meta_1, vendas_meta_2, vendas_meta_3
            FROM metas_comerciais
            WHERE empresa_id = ? AND competencia = ?
        """, (empresa_id, mes_selecionado)).fetchone()
        estoque = conexao.execute("""
            SELECT codigo, nome, categoria, quantidade_estoque, estoque_minimo
            FROM produtos
            WHERE empresa_id = ? AND quantidade_estoque > 0
            ORDER BY nome COLLATE NOCASE
        """, (empresa_id,)).fetchall()
    finally:
        conexao.close()

    vendas_por_dia = {
        int(linha["dia"]): {
            "quantidade": int(linha["quantidade"]),
            "valor": float(linha["valor"] or 0),
        }
        for linha in vendas_diarias
    }
    quantidade_dias = __import__("calendar").monthrange(referencia.year, referencia.month)[1]
    dias = [
        {
            "dia": dia,
            "quantidade_vendas": vendas_por_dia.get(dia, {}).get("quantidade", 0),
            "vendas": vendas_por_dia.get(dia, {}).get("valor", 0),
        }
        for dia in range(1, quantidade_dias + 1)
    ]
    total_vendas = sum(item["vendas"] for item in dias)
    quantidade_vendas = sum(item["quantidade_vendas"] for item in dias)
    metas_vendas = [
        float(metas[f"vendas_meta_{nivel}"] or 0) if metas else 0
        for nivel in range(1, 4)
    ]

    return jsonify(
        mes=mes_selecionado,
        total_vendas=float(total_vendas),
        quantidade_vendas=quantidade_vendas,
        ticket_medio=float(total_vendas / quantidade_vendas) if quantidade_vendas else 0,
        metas_vendas=metas_vendas,
        dias=dias,
        estoque=[dict(item) for item in estoque],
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
            if calibracao["locacao_id"]:
                etapa_locacao = (
                    "Pronta para transporte"
                    if dados["situacao"] == "Concluída"
                    and dados["resultado"] == "Aprovado"
                    else "Aguardando calibração"
                )
                conexao.execute("""
                    UPDATE locacoes SET etapa_operacional = ?
                    WHERE id = ? AND empresa_id = ? AND situacao = 'Ativa'
                """, (etapa_locacao, calibracao["locacao_id"], empresa_id))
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
    ver_locacoes_da_equipe = pode_ver_todos_os_setores_comerciais()
    if session.get("perfil") == "Financeiro" and not ver_locacoes_da_equipe:
        return "O Financeiro não tem acesso aos registros operacionais de locação.", 403
    if not ver_locacoes_da_equipe and not session.get("colaborador_id"):
        return "Este login precisa ser vinculado ao colaborador no RH para acessar as locações.", 403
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

        colaboradores_comissionados = cursor.execute("""
            SELECT id, nome
            FROM colaboradores
            WHERE empresa_id = ? AND situacao = 'Ativo'
              AND comissionado_locacao = 1
            ORDER BY nome
        """, (empresa_id,)).fetchall()
        responsaveis_locacao = cursor.execute("""
            SELECT id, nome
            FROM colaboradores
            WHERE empresa_id = ? AND situacao = 'Ativo'
            ORDER BY nome
        """, (empresa_id,)).fetchall()

        configuracao_locacao = cursor.execute("""
            SELECT percentual_comissao_locacao, base_comissao_locacao
            FROM rh_configuracoes
            WHERE empresa_id = ?
        """, (empresa_id,)).fetchone()
        base_comissao_locacao = (
            configuracao_locacao["base_comissao_locacao"] or "empresa"
            if configuracao_locacao else "empresa"
        )
        if base_comissao_locacao not in ("empresa", "individual"):
            conexao.rollback()
            conexao.close()
            return "A base da comissão de locações está inválida. Revise as regras no RH.", 400
        percentual_locacao = None
        if colaboradores_comissionados:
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

        if ver_locacoes_da_equipe:
            colaborador_texto = request.form.get("colaborador_id", "").strip()
            try:
                colaborador_id = int(colaborador_texto) if colaborador_texto else None
            except ValueError:
                conexao.rollback()
                conexao.close()
                return "Selecione um colaborador responsável válido.", 400
        else:
            colaborador_id = session.get("colaborador_id")

        colaborador_responsavel = None
        if colaborador_id is not None:
            colaborador_responsavel = next(
                (item for item in responsaveis_locacao if item["id"] == colaborador_id),
                None
            )
            if colaborador_responsavel is None:
                conexao.rollback()
                conexao.close()
                return "O colaborador responsável não está ativo.", 400

        if base_comissao_locacao == "individual" and colaboradores_comissionados:
            if colaborador_responsavel is None or not any(
                item["id"] == colaborador_responsavel["id"]
                for item in colaboradores_comissionados
            ):
                conexao.rollback()
                conexao.close()
                return "Selecione um responsável habilitado para receber comissão de locação.", 400
            colaboradores_comissao = [colaborador_responsavel]
        else:
            colaboradores_comissao = colaboradores_comissionados

        # Verifica se o equipamento está disponível
        equipamento = cursor.execute("""
            SELECT id, nome, marca, modelo, numero_serie, tipo_gas, situacao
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
            WHERE id = ? AND empresa_id = ? AND cliente_locacoes = 1
        """, (cliente_id, empresa_id)).fetchone()
        if cliente is None:
            conexao.rollback()
            conexao.close()
            return "Cliente não encontrado.", 404

        cursor.execute("""
            INSERT INTO locacoes (
                empresa_id, cliente_id, equipamento_id,
                modalidade, data_retirada, data_prevista_devolucao,
                valor, situacao, observacoes, colaborador_id,
                etapa_operacional
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Ativa', ?, ?, 'Aguardando calibração')
        """, (
            empresa_id, cliente_id, equipamento_id,
            modalidade, data_retirada_texto,
            data_prevista_texto, float(valor), observacoes,
            colaborador_id
        ))
        # Identifica a locação que acabou de ser cadastrada
        locacao_id = cursor.lastrowid

        # Toda locação passa pelo laboratório antes de ser liberada para transporte.
        cursor.execute("""
            INSERT INTO calibracoes (
                empresa_id, cliente_id, nome_equipamento, marca, modelo,
                numero_serie, tipo_gas, data_entrada, situacao, resultado,
                observacoes, locacao_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Recebido', 'Pendente', ?, ?)
        """, (
            empresa_id, cliente_id, equipamento["nome"], equipamento["marca"],
            equipamento["modelo"], equipamento["numero_serie"] or "Não informado",
            equipamento["tipo_gas"], date.today().isoformat(),
            f"Calibração prévia ao envio da locação {locacao_id}.", locacao_id,
        ))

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

        if percentual_locacao is not None and colaboradores_comissao:
            valor_comissao_locacao = (
                valor * percentual_locacao / Decimal("100")
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            for colaborador in colaboradores_comissao:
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
        "SELECT * FROM clientes WHERE empresa_id = ? AND cliente_locacoes = 1 ORDER BY nome",
        (empresa_id,)
    ).fetchall()

    equipamentos = cursor.execute("""
        SELECT * FROM equipamentos
        WHERE empresa_id = ? AND situacao = 'Disponível'
        ORDER BY nome
    """, (empresa_id,)).fetchall()

    filtro_responsavel = "" if ver_locacoes_da_equipe else " AND id = ?"
    parametros_responsaveis = (empresa_id,) if ver_locacoes_da_equipe else (
        empresa_id, session.get("colaborador_id")
    )
    colaboradores_locacao = cursor.execute("""
        SELECT id, nome
        FROM colaboradores
        WHERE empresa_id = ? AND situacao = 'Ativo'
    """ + filtro_responsavel + """
        ORDER BY nome
    """, parametros_responsaveis).fetchall()
    configuracao_locacao = cursor.execute("""
        SELECT base_comissao_locacao
        FROM rh_configuracoes
        WHERE empresa_id = ?
    """, (empresa_id,)).fetchone()
    base_comissao_locacao = (
        configuracao_locacao["base_comissao_locacao"] or "empresa"
        if configuracao_locacao else "empresa"
    )

    hoje = date.today().isoformat()
    busca_locacao = request.args.get("busca", "").strip()[:100]
    situacao_locacao = request.args.get("situacao", "").strip()
    if situacao_locacao not in ("", "Ativa", "Atrasada", "Finalizada"):
        situacao_locacao = ""

    filtros_locacoes = []
    parametros_locacoes = [empresa_id]
    if not ver_locacoes_da_equipe:
        filtros_locacoes.append("locacoes.colaborador_id = ?")
        parametros_locacoes.append(session.get("colaborador_id"))
    if busca_locacao:
        filtros_locacoes.append("(clientes.nome LIKE ? OR equipamentos.nome LIKE ?)")
        termo_busca = f"%{busca_locacao}%"
        parametros_locacoes.extend((termo_busca, termo_busca))
    if situacao_locacao == "Ativa":
        filtros_locacoes.append("locacoes.situacao = 'Ativa' AND locacoes.data_prevista_devolucao >= ?")
        parametros_locacoes.append(hoje)
    elif situacao_locacao == "Atrasada":
        filtros_locacoes.append("locacoes.situacao = 'Ativa' AND locacoes.data_prevista_devolucao < ?")
        parametros_locacoes.append(hoje)
    elif situacao_locacao == "Finalizada":
        filtros_locacoes.append("locacoes.situacao != 'Ativa'")
    where_locacoes = " AND ".join(filtros_locacoes)
    if where_locacoes:
        where_locacoes = " AND " + where_locacoes
    registros = cursor.execute("""
        SELECT locacoes.*, clientes.nome AS cliente_nome,
               equipamentos.nome AS equipamento_nome,
               responsavel.nome AS colaborador_responsavel_nome
        FROM locacoes
        JOIN clientes ON clientes.id = locacoes.cliente_id
        JOIN equipamentos ON equipamentos.id = locacoes.equipamento_id
        LEFT JOIN colaboradores AS responsavel
          ON responsavel.id = locacoes.colaborador_id
          AND responsavel.empresa_id = locacoes.empresa_id
        WHERE locacoes.empresa_id = ?
    """ + where_locacoes + """
        ORDER BY locacoes.id DESC
    """, tuple(parametros_locacoes)).fetchall()

    competencia_metas = date.today().strftime("%Y-%m")
    metas_locacoes = cursor.execute("""
        SELECT locacoes_meta_1, locacoes_meta_2, locacoes_meta_3
        FROM metas_comerciais
        WHERE empresa_id = ? AND competencia = ?
    """, (empresa_id, competencia_metas)).fetchone()
    filtro_valor_locacao = "" if ver_locacoes_da_equipe else " AND colaborador_id = ?"
    parametros_valor_locacao = (empresa_id, competencia_metas) if ver_locacoes_da_equipe else (
        empresa_id, competencia_metas, session.get("colaborador_id")
    )
    valor_contratos_mes = cursor.execute("""
        SELECT COALESCE(SUM(valor), 0)
        FROM locacoes
        WHERE empresa_id = ? AND substr(data_retirada, 1, 7) = ?
          AND situacao != 'Cancelada'
    """ + filtro_valor_locacao, parametros_valor_locacao).fetchone()[0]


    conexao.close()

    return render_template(
        "locacoes.html",
        clientes=clientes,
        equipamentos=equipamentos,
        colaboradores_locacao=colaboradores_locacao,
        base_comissao_locacao=base_comissao_locacao,
        registros=registros,
        hoje=hoje,
        competencia_metas=competencia_metas,
        metas_locacoes=metas_locacoes,
        valor_contratos_mes=valor_contratos_mes,
        ver_locacoes_da_equipe=ver_locacoes_da_equipe,
        busca_locacao=busca_locacao,
        situacao_locacao=situacao_locacao,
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
                etapa_operacional = 'Devolvida',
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


@app.route("/logistica/locacoes")
def locacoes_logistica():
    from secrets import token_urlsafe
    if not session.get("csrf_propostas"):
        session["csrf_propostas"] = token_urlsafe(32)
    conexao = conectar()
    registros = conexao.execute("""
        SELECT l.id, l.data_retirada, l.data_prevista_devolucao,
               l.etapa_operacional, l.transportadora, l.codigo_rastreamento,
               l.data_despacho, c.nome AS cliente, c.telefone, c.endereco,
               e.nome AS equipamento, e.numero_serie
        FROM locacoes l
        JOIN clientes c ON c.id = l.cliente_id AND c.empresa_id = l.empresa_id
        JOIN equipamentos e ON e.id = l.equipamento_id AND e.empresa_id = l.empresa_id
        WHERE l.empresa_id = ? AND l.etapa_operacional IN
              ('Pronta para transporte', 'Despachada', 'Entregue')
        ORDER BY l.id DESC
    """, (session["empresa_id"],)).fetchall()
    conexao.close()
    return render_template("locacoes_logistica.html", registros=registros,
                           csrf_token=session["csrf_propostas"])


@app.route("/logistica/locacoes/<int:locacao_id>", methods=["POST"])
def atualizar_etapa_locacao(locacao_id):
    from hmac import compare_digest
    token = request.form.get("csrf_token", "")
    esperado = session.get("csrf_propostas", "")
    if not token or not esperado or not compare_digest(token, esperado):
        return "Solicitação não autorizada.", 403
    etapa = request.form.get("etapa", "")
    conexao = conectar()
    locacao = conexao.execute("""
        SELECT etapa_operacional FROM locacoes
        WHERE id = ? AND empresa_id = ? AND situacao = 'Ativa'
    """, (locacao_id, session["empresa_id"])).fetchone()
    if not locacao:
        conexao.close()
        return "Locação não encontrada para expedição.", 404
    etapa_atual = locacao["etapa_operacional"]
    transicoes = {
        "Pronta para transporte": "Despachada",
        "Despachada": "Entregue",
    }
    if transicoes.get(etapa_atual) != etapa:
        conexao.close()
        return "Etapa de transporte inválida.", 400
    transportadora = request.form.get("transportadora", "").strip()[:150]
    rastreio = request.form.get("codigo_rastreamento", "").strip()[:150]
    if etapa == "Despachada" and not transportadora:
        conexao.close()
        return "Informe a transportadora antes do despacho.", 400
    data_despacho = date.today().isoformat() if etapa == "Despachada" else None
    conexao.execute("""
        UPDATE locacoes SET etapa_operacional = ?, transportadora = ?,
            codigo_rastreamento = ?, data_despacho = COALESCE(?, data_despacho)
        WHERE id = ? AND empresa_id = ?
    """, (etapa, transportadora or None, rastreio or None,
          data_despacho, locacao_id, session["empresa_id"]))
    conexao.commit()
    conexao.close()
    return redirect(url_for("locacoes_logistica"))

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
                observacoes,
                criado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, 'Pendente', ?, datetime('now','localtime'))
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
                SELECT id, empresa_id, nome, perfil, senha_hash,
                       colaborador_id, acesso_personalizado,
                       deve_alterar_senha
                FROM usuarios
                WHERE empresa_id = 1
                  AND email = ? COLLATE NOCASE
                  AND ativo = 1
                  AND (
                      colaborador_id IS NULL
                      OR EXISTS (
                          SELECT 1 FROM colaboradores AS c
                          WHERE c.id = usuarios.colaborador_id
                            AND c.empresa_id = usuarios.empresa_id
                            AND c.situacao = 'Ativo'
                      )
                  )
            """, (email,)).fetchone()
        finally:
            conexao.close()

        credenciais_validas = bool(
            usuario and check_password_hash(usuario["senha_hash"], senha)
        )
        horario_ok = True
        if credenciais_validas:
            conexao = conectar()
            try:
                horario_ok, _ = horario_usuario_permitido(
                    conexao, usuario["id"], agora_sgf()
                )
            finally:
                conexao.close()

        if credenciais_validas and horario_ok:
            session.clear()
            session["usuario_id"] = usuario["id"]
            session["empresa_id"] = usuario["empresa_id"]
            session["perfil"] = usuario["perfil"]
            session["nome"] = usuario["nome"]
            session["deve_alterar_senha"] = bool(
                usuario["deve_alterar_senha"]
            )

            if usuario["acesso_personalizado"]:
                conexao = conectar()
                modulos = {
                    linha["modulo"] for linha in conexao.execute("""
                        SELECT modulo FROM usuario_acessos WHERE usuario_id = ?
                    """, (usuario["id"],)).fetchall()
                }
                conexao.close()
                session["acesso_personalizado"] = True
                session["modulos"] = sorted(modulos)
                if usuario["deve_alterar_senha"]:
                    return redirect(url_for("alterar_senha_primeiro_acesso"))
                destinos = (
                    ("vendas", "vendas"),
                    ("supervisao_comercial", "supervisao_comercial"),
                    ("locacoes", "locacoes"),
                    ("visao_geral", "inicio"),
                    ("comercial", "vendas"),
                    ("estoque_consulta", "estoque_consulta"),
                    ("logistica", "produtos"),
                    ("rh", "recursos_humanos"),
                    ("financeiro", "fluxo_caixa"),
                    ("painel_tv", "painel_comercial_tv"),
                )
                for modulo, endpoint in destinos:
                    if modulo == "visao_geral" and not (
                        usuario["perfil"] == "Proprietario"
                        or "supervisao_comercial" in modulos
                    ):
                        continue
                    if modulo in modulos:
                        return redirect(url_for(endpoint))
                session.clear()
                erro = "Este login ainda não tem nenhuma área liberada."
                return render_template_string("""
                    <!DOCTYPE html><html lang="pt-BR"><head>
                    <meta charset="UTF-8"><title>Login | SGF Industrial</title>
                    </head><body><p>{{ erro }}</p><a href="{{ url_for('login') }}">Voltar ao login</a></body></html>
                """, erro=erro), 403
            
            
            if usuario["deve_alterar_senha"]:
                return redirect(url_for("alterar_senha_primeiro_acesso"))

            # Logistica entra diretamente no estoque
            if usuario["perfil"] == "Logistica":
                return redirect(url_for("produtos"))

            # Comercial entra diretamente em Vendas
            if usuario["perfil"] == "Comercial":
                return redirect(url_for("vendas"))

            if usuario["perfil"] == "Financeiro":
                return redirect(url_for("fluxo_caixa"))
            return redirect(url_for("inicio"))



        if credenciais_validas and not horario_ok:
            erro = "Acesso fora dos dias ou horários autorizados."
        else:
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
# TROCA OBRIGATORIA DE SENHA
# ==========================================

@app.route("/alterar-senha", methods=["GET", "POST"])
def alterar_senha_primeiro_acesso():
    from hmac import compare_digest
    from secrets import token_urlsafe

    empresa_id = session.get("empresa_id")
    usuario_id = session.get("usuario_id")
    if not empresa_id or not usuario_id:
        session.clear()
        return redirect(url_for("login"))

    conexao = conectar()
    usuario = conexao.execute("""
        SELECT deve_alterar_senha FROM usuarios
        WHERE id = ? AND empresa_id = ? AND ativo = 1
    """, (usuario_id, empresa_id)).fetchone()
    if usuario is None:
        conexao.close()
        session.clear()
        return redirect(url_for("login"))
    if not usuario["deve_alterar_senha"]:
        conexao.close()
        if session.get("acesso_personalizado"):
            destinos = (
                ("vendas", "vendas"),
                ("supervisao_comercial", "supervisao_comercial"),
                ("locacoes", "locacoes"),
                ("visao_geral", "inicio"),
                ("comercial", "vendas"),
                ("estoque_consulta", "estoque_consulta"),
                ("logistica", "produtos"),
                ("rh", "recursos_humanos"),
                ("financeiro", "fluxo_caixa"),
                ("painel_tv", "painel_comercial_tv"),
            )
            for modulo, endpoint in destinos:
                if modulo == "visao_geral" and not (
                    session.get("perfil") == "Proprietario"
                    or "supervisao_comercial" in session.get("modulos", [])
                ):
                    continue
                if modulo in session.get("modulos", []):
                    return redirect(url_for(endpoint))
        if session.get("perfil") == "Logistica":
            return redirect(url_for("produtos"))
        if session.get("perfil") == "Comercial":
            return redirect(url_for("vendas"))
        return redirect(url_for("inicio"))

    token = session.get("csrf_troca_senha")
    if not token:
        token = token_urlsafe(32)
        session["csrf_troca_senha"] = token

    erro = None
    if request.method == "POST":
        token_enviado = request.form.get("csrf_token", "")
        if not token_enviado or not compare_digest(token, token_enviado):
            conexao.close()
            return "Solicitação não autorizada.", 403

        nova_senha = request.form.get("nova_senha", "")
        confirmar_senha = request.form.get("confirmar_senha", "")
        if len(nova_senha) < 10:
            erro = "A nova senha precisa ter pelo menos 10 caracteres."
        elif nova_senha != confirmar_senha:
            erro = "A confirmação da senha não corresponde."
        else:
            conexao.execute("""
                UPDATE usuarios
                SET senha_hash = ?, deve_alterar_senha = 0
                WHERE id = ? AND empresa_id = ?
            """, (generate_password_hash(nova_senha), usuario_id, empresa_id))
            conexao.commit()
            conexao.close()
            session["deve_alterar_senha"] = False
            session.pop("csrf_troca_senha", None)
            if session.get("acesso_personalizado"):
                destinos = (
                    ("vendas", "vendas"),
                    ("supervisao_comercial", "supervisao_comercial"),
                    ("locacoes", "locacoes"),
                    ("visao_geral", "inicio"),
                    ("comercial", "vendas"),
                    ("estoque_consulta", "estoque_consulta"),
                    ("logistica", "produtos"),
                    ("rh", "recursos_humanos"),
                    ("financeiro", "fluxo_caixa"),
                    ("painel_tv", "painel_comercial_tv"),
                )
                for modulo, endpoint in destinos:
                    if modulo == "visao_geral" and not (
                        session.get("perfil") == "Proprietario"
                        or "supervisao_comercial" in session.get("modulos", [])
                    ):
                        continue
                    if modulo in session.get("modulos", []):
                        return redirect(url_for(endpoint))
            if session.get("perfil") == "Logistica":
                return redirect(url_for("produtos"))
            if session.get("perfil") == "Comercial":
                return redirect(url_for("vendas"))
            return redirect(url_for("inicio"))

    conexao.close()
    return render_template(
        "alterar_senha.html", csrf_token=token, erro=erro
    )


# ==========================================
# SAIR DO SISTEMA
# ==========================================

@app.route("/logout", methods=["POST"])
def logout():
    usuario_sessao_id = session.get("usuario_sessao_id")
    if usuario_sessao_id:
        conexao = conectar()
        agora_texto = agora_sgf().isoformat(timespec="seconds")
        conexao.execute("""
            UPDATE usuario_sessoes
            SET fim_em = ?, ultima_atividade = ?, motivo_fim = 'Logout pelo usuário'
            WHERE id = ? AND fim_em IS NULL
        """, (agora_texto, agora_texto, usuario_sessao_id))
        conexao.commit()
        conexao.close()
    session.clear()
    return redirect(url_for("login"))


# ==========================================
# VENDAS DO MES
# ==========================================


@app.route("/supervisao-comercial")
def supervisao_comercial():
    if not pode_ver_todos_os_setores_comerciais():
        return "Acesso restrito à supervisão comercial.", 403
    competencia = request.args.get("mes", date.today().strftime("%Y-%m"))
    try:
        datetime.strptime(competencia, "%Y-%m")
    except ValueError:
        return "Selecione um mês válido.", 400
    conexao = conectar()
    empresa_id = session["empresa_id"]
    vendas_por_pessoa = conexao.execute("""
        SELECT COALESCE(col.nome, 'Sem vendedor atribuído') AS colaborador,
               COUNT(DISTINCT v.id) AS quantidade,
               COALESCE(SUM(v.valor_total), 0) AS total
        FROM vendas v
        LEFT JOIN colaboradores col
          ON col.id = v.vendedor_id AND col.empresa_id = v.empresa_id
        WHERE v.empresa_id = ? AND substr(v.data_venda, 1, 7) = ?
        GROUP BY v.vendedor_id, col.nome
        ORDER BY total DESC, colaborador COLLATE NOCASE
    """, (empresa_id, competencia)).fetchall()
    vendas_detalhadas = conexao.execute("""
        SELECT v.id, v.data_venda, v.valor_total,
               COALESCE(col.nome, 'Sem vendedor atribuído') AS colaborador,
               COALESCE(cl.nome, 'Cliente não informado') AS cliente,
               COALESCE((
                   SELECT GROUP_CONCAT(COALESCE(prod.nome, 'Produto') || ' (' || iv.quantidade || ')', ', ')
                   FROM itens_venda iv
                   LEFT JOIN produtos prod ON prod.id = iv.produto_id AND prod.empresa_id = iv.empresa_id
                   WHERE iv.venda_id = v.id AND iv.empresa_id = v.empresa_id
               ), 'Sem itens') AS itens
        FROM vendas v
        LEFT JOIN colaboradores col ON col.id = v.vendedor_id AND col.empresa_id = v.empresa_id
        LEFT JOIN clientes cl ON cl.id = v.cliente_id AND cl.empresa_id = v.empresa_id
        WHERE v.empresa_id = ? AND substr(v.data_venda, 1, 7) = ?
        ORDER BY v.data_venda DESC, v.id DESC
    """, (empresa_id, competencia)).fetchall()
    locacoes_por_pessoa = conexao.execute("""
        SELECT COALESCE(col.nome, 'Sem responsável atribuído') AS colaborador,
               COUNT(DISTINCT l.id) AS quantidade,
               COALESCE(SUM(l.valor), 0) AS total
        FROM locacoes l
        LEFT JOIN colaboradores col
          ON col.id = l.colaborador_id AND col.empresa_id = l.empresa_id
        WHERE l.empresa_id = ? AND substr(l.data_retirada, 1, 7) = ?
          AND l.situacao != 'Cancelada'
        GROUP BY l.colaborador_id, col.nome
        ORDER BY total DESC, colaborador COLLATE NOCASE
    """, (empresa_id, competencia)).fetchall()
    locacoes_detalhadas = conexao.execute("""
        SELECT l.id, l.data_retirada, l.valor, l.situacao,
               COALESCE(col.nome, 'Sem responsável atribuído') AS colaborador,
               COALESCE(cl.nome, 'Cliente não informado') AS cliente,
               COALESCE(eq.nome, 'Equipamento') AS equipamento
        FROM locacoes l
        LEFT JOIN colaboradores col ON col.id = l.colaborador_id AND col.empresa_id = l.empresa_id
        LEFT JOIN clientes cl ON cl.id = l.cliente_id AND cl.empresa_id = l.empresa_id
        LEFT JOIN equipamentos eq ON eq.id = l.equipamento_id AND eq.empresa_id = l.empresa_id
        WHERE l.empresa_id = ? AND substr(l.data_retirada, 1, 7) = ?
          AND l.situacao != 'Cancelada'
        ORDER BY l.data_retirada DESC, l.id DESC
    """, (empresa_id, competencia)).fetchall()
    conexao.close()
    return render_template(
        "supervisao_comercial.html", competencia=competencia,
        vendas_por_pessoa=vendas_por_pessoa,
        vendas_detalhadas=vendas_detalhadas,
        locacoes_por_pessoa=locacoes_por_pessoa,
        locacoes_detalhadas=locacoes_detalhadas,
        total_vendas=sum(float(x["total"] or 0) for x in vendas_por_pessoa),
        total_locacoes=sum(float(x["total"] or 0) for x in locacoes_por_pessoa),
    )


@app.route("/vendas", methods=["GET", "POST"])
def vendas():

    mes_atual = date.today().strftime("%Y-%m")
    empresa_id = session["empresa_id"]
    ver_vendas_da_equipe = pode_ver_todos_os_setores_comerciais()
    if session.get("perfil") == "Financeiro" and not ver_vendas_da_equipe:
        return "O Financeiro não tem acesso aos registros operacionais de vendas.", 403
    if not ver_vendas_da_equipe and not session.get("colaborador_id"):
        return "Este login precisa ser vinculado ao colaborador no RH para acessar as vendas.", 403

   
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

        if not ver_vendas_da_equipe:
            vendedor_id = session.get("colaborador_id")

        if cliente_id <= 0 or produto_id <= 0 or quantidade <= 0:
            return "Informe dados validos para a venda.", 400

        conexao_venda = conectar()

        try:
            # Garante que as operacoes sejam feitas juntas
            conexao_venda.execute("BEGIN IMMEDIATE")

            cliente = conexao_venda.execute("""
                SELECT id FROM clientes
                WHERE id = ? AND empresa_id = ? AND cliente_vendas = 1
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
        filtro_vendedor = "" if ver_vendas_da_equipe else " AND v.vendedor_id = ?"
        parametros_vendas = (empresa_id, mes_atual) if ver_vendas_da_equipe else (
            empresa_id, mes_atual, session.get("colaborador_id")
        )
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
        """ + filtro_vendedor + """
            ORDER BY v.data_venda DESC, v.id DESC
        """, parametros_vendas).fetchall()

     
        # Indicadores de vendas do mes
        total_vendas_mes = len(lista_vendas)

        faturamento_mes = sum(
            float(venda["valor_total"] or 0)
            for venda in lista_vendas
        )

        metas_vendas = conexao.execute("""
            SELECT vendas_meta_1, vendas_meta_2, vendas_meta_3
            FROM metas_comerciais
            WHERE empresa_id = ? AND competencia = ?
        """, (empresa_id, mes_atual)).fetchone()
   

     
        # Clientes disponíveis para venda
        lista_clientes = conexao.execute("""
            SELECT id, nome
            FROM clientes
            WHERE empresa_id = ? AND cliente_vendas = 1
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

        filtro_lista_vendedores = "" if ver_vendas_da_equipe else " AND id = ?"
        parametros_vendedores = (empresa_id,) if ver_vendas_da_equipe else (
            empresa_id, session.get("colaborador_id")
        )
        vendedores = conexao.execute("""
            SELECT id, nome
            FROM colaboradores
            WHERE empresa_id = ? AND situacao = 'Ativo'
              AND comissionado = 1
        """ + filtro_lista_vendedores + """
            ORDER BY nome
        """, parametros_vendedores).fetchall()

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
        faturamento_mes=faturamento_mes,
        metas_vendas=metas_vendas,
        pode_escolher_vendedor=ver_vendas_da_equipe,
        vendedor_logado=(vendedores[0]["nome"] if not ver_vendas_da_equipe and vendedores else None),
    )





if __name__ == "__main__":
    app.run(debug=True)


