
import sqlite3


def conectar():
    conexao = sqlite3.connect("sgf_industrial.db")
    conexao.row_factory = sqlite3.Row
    return conexao


def criar_tabelas():
    conexao = conectar()
    cursor = conexao.cursor()

    # Tabela de empresas
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS empresas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            cnpj TEXT,
            telefone TEXT,
            email TEXT
        )
    """)

    # Tabela de clientes
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS clientes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            documento TEXT,
            telefone TEXT,
            email TEXT,
            endereco TEXT,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id)
        )
    """)

    colunas_clientes = {
        coluna["name"]
        for coluna in cursor.execute("PRAGMA table_info(clientes)").fetchall()
    }
    if "cliente_vendas" not in colunas_clientes:
        cursor.execute(
            "ALTER TABLE clientes ADD COLUMN cliente_vendas INTEGER NOT NULL DEFAULT 1"
        )
    if "cliente_locacoes" not in colunas_clientes:
        cursor.execute(
            "ALTER TABLE clientes ADD COLUMN cliente_locacoes INTEGER NOT NULL DEFAULT 1"
        )

    # Dados adicionais do cadastro comercial e fiscal do cliente.
    novas_colunas_clientes = {
        "nome_fantasia": "TEXT",
        "inscricao_estadual": "TEXT",
        "inscricao_municipal": "TEXT",
        "contato_responsavel": "TEXT",
        "email_fiscal": "TEXT",
        "cep": "TEXT",
        "logradouro": "TEXT",
        "numero_endereco": "TEXT",
        "complemento": "TEXT",
        "bairro": "TEXT",
        "cidade": "TEXT",
        "uf": "TEXT",
    }
    for nome_coluna, tipo_coluna in novas_colunas_clientes.items():
        if nome_coluna not in colunas_clientes:
            cursor.execute(
                f"ALTER TABLE clientes ADD COLUMN {nome_coluna} {tipo_coluna}"
            )

      # Tabela de produtos
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS produtos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            codigo TEXT NOT NULL,
            nome TEXT NOT NULL,
            descricao TEXT,
            categoria TEXT,
            preco_venda REAL DEFAULT 0,
            quantidade_estoque INTEGER DEFAULT 0,
            estoque_minimo INTEGER DEFAULT 0,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            UNIQUE (empresa_id, codigo)
        )
    """)
    
    # Tabela de movimentações de estoque
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS movimentacoes_estoque (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            produto_id INTEGER NOT NULL,
            tipo TEXT NOT NULL,
            quantidade INTEGER NOT NULL,
            motivo TEXT,
            data_movimentacao TEXT NOT NULL,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (produto_id) REFERENCES produtos(id)
        )
    """)


    # Atualização de produtos já cadastrados
    colunas_produtos = [
        coluna["name"]
        for coluna in cursor.execute("PRAGMA table_info(produtos)").fetchall()
    ]

    if "codigo" not in colunas_produtos:
        cursor.execute("ALTER TABLE produtos ADD COLUMN codigo TEXT")

    if "estoque_minimo" not in colunas_produtos:
        cursor.execute("""
            ALTER TABLE produtos
            ADD COLUMN estoque_minimo INTEGER DEFAULT 0
        """)
    # Tabela de equipamentos
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS equipamentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            marca TEXT,
            modelo TEXT,
            numero_serie TEXT,
            tipo_gas TEXT,
            situacao TEXT DEFAULT 'Disponível',
            valor_diaria REAL DEFAULT 0,
            valor_semanal REAL DEFAULT 0,
            valor_mensal REAL DEFAULT 0,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id)
        )
    """)
        # Tabela de locações
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS locacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            cliente_id INTEGER NOT NULL,
            equipamento_id INTEGER NOT NULL,
            modalidade TEXT NOT NULL,
            data_retirada TEXT NOT NULL,
            data_prevista_devolucao TEXT NOT NULL,
            data_devolucao TEXT,
            valor REAL DEFAULT 0,
            situacao TEXT DEFAULT 'Ativa',
            observacoes TEXT,
            colaborador_id INTEGER,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (cliente_id) REFERENCES clientes(id),
            FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
        )
    """)

    colunas_locacoes = [
        coluna["name"] for coluna in cursor.execute(
            "PRAGMA table_info(locacoes)"
        ).fetchall()
    ]
    if "colaborador_id" not in colunas_locacoes:
        cursor.execute("ALTER TABLE locacoes ADD COLUMN colaborador_id INTEGER")
    colunas_locacoes = {
        coluna["name"] for coluna in cursor.execute("PRAGMA table_info(locacoes)").fetchall()
    }
    for coluna, tipo in (
        ("etapa_operacional", "TEXT NOT NULL DEFAULT 'Em operação'"),
        ("transportadora", "TEXT"),
        ("codigo_rastreamento", "TEXT"),
        ("data_despacho", "TEXT"),
    ):
        if coluna not in colunas_locacoes:
            cursor.execute(f"ALTER TABLE locacoes ADD COLUMN {coluna} {tipo}")

    # Registros de calibração de equipamentos recebidos dos clientes
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS calibracoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            cliente_id INTEGER NOT NULL,
            nome_equipamento TEXT NOT NULL,
            marca TEXT,
            modelo TEXT,
            numero_serie TEXT NOT NULL,
            tipo_gas TEXT,
            data_entrada TEXT NOT NULL,
            tecnico_responsavel TEXT,
            situacao TEXT NOT NULL DEFAULT 'Recebido',
            resultado TEXT NOT NULL DEFAULT 'Pendente',
            data_conclusao TEXT,
            proxima_calibracao TEXT,
            numero_certificado TEXT,
            observacoes TEXT,
            locacao_id INTEGER,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (cliente_id) REFERENCES clientes(id)
        )
    """)
    colunas_calibracoes = {
        coluna["name"] for coluna in cursor.execute("PRAGMA table_info(calibracoes)").fetchall()
    }
    if "locacao_id" not in colunas_calibracoes:
        cursor.execute("ALTER TABLE calibracoes ADD COLUMN locacao_id INTEGER")
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_calibracoes_empresa_data
        ON calibracoes (empresa_id, data_entrada)
    """)

        # Tabela de contas a receber
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS contas_receber (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            cliente_id INTEGER,
            locacao_id INTEGER,
            descricao TEXT NOT NULL,
            valor REAL NOT NULL,
            data_emissao TEXT,
            data_vencimento TEXT NOT NULL,
            data_recebimento TEXT,
            situacao TEXT DEFAULT 'Pendente',
            observacoes TEXT,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (cliente_id) REFERENCES clientes(id),
            FOREIGN KEY (locacao_id) REFERENCES locacoes(id)
        )
    """)

    # Tabela de contas a pagar
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS contas_pagar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            descricao TEXT NOT NULL,
            categoria TEXT,
            fornecedor TEXT,
            valor REAL NOT NULL,
            data_emissao TEXT,
            data_vencimento TEXT NOT NULL,
            data_pagamento TEXT,
            situacao TEXT DEFAULT 'Pendente',
            observacoes TEXT,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id)
        )
    """)
    
    # Data e hora reais de cadastro das contas a pagar.
    # Registros antigos permanecem NULL quando não há data confiável.
    colunas_contas_pagar = {
        coluna["name"] for coluna in cursor.execute("PRAGMA table_info(contas_pagar)").fetchall()
    }
    if "criado_em" not in colunas_contas_pagar:
        cursor.execute("ALTER TABLE contas_pagar ADD COLUMN criado_em TEXT")

    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS trg_contas_pagar_criado_em
        AFTER INSERT ON contas_pagar
        FOR EACH ROW
        WHEN NEW.criado_em IS NULL
        BEGIN
            UPDATE contas_pagar
            SET criado_em = datetime('now', 'localtime')
            WHERE id = NEW.id;
        END
    """)

    # Tabela de usuarios do SGF Industrial
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            email TEXT NOT NULL COLLATE NOCASE,
            senha_hash TEXT NOT NULL,
            perfil TEXT NOT NULL CHECK (
                perfil IN (
                    'Proprietario',
                    'Financeiro',
                    'Logistica',
                    'Comercial'
                )
            ),
            ativo INTEGER NOT NULL DEFAULT 1
                CHECK (ativo IN (0, 1)),
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            UNIQUE (empresa_id, email)
        )
    """)

    # Permite vincular um login a um colaborador e definir acessos por módulo.
    colunas_usuarios = [
        coluna["name"] for coluna in cursor.execute(
            "PRAGMA table_info(usuarios)"
        ).fetchall()
    ]
    if "colaborador_id" not in colunas_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN colaborador_id INTEGER")
    if "acesso_personalizado" not in colunas_usuarios:
        cursor.execute("""
            ALTER TABLE usuarios ADD COLUMN acesso_personalizado INTEGER
            NOT NULL DEFAULT 0 CHECK (acesso_personalizado IN (0, 1))
        """)
    if "deve_alterar_senha" not in colunas_usuarios:
        cursor.execute("""
            ALTER TABLE usuarios ADD COLUMN deve_alterar_senha INTEGER
            NOT NULL DEFAULT 0 CHECK (deve_alterar_senha IN (0, 1))
        """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuario_acessos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            modulo TEXT NOT NULL,
            UNIQUE (usuario_id, modulo),
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuario_horarios (
            usuario_id INTEGER NOT NULL,
            dia_semana INTEGER NOT NULL CHECK (dia_semana BETWEEN 1 AND 7),
            hora_inicio TEXT NOT NULL,
            hora_fim TEXT NOT NULL,
            PRIMARY KEY (usuario_id, dia_semana),
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuario_sessoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            empresa_id INTEGER NOT NULL,
            usuario_nome TEXT NOT NULL DEFAULT '',
            inicio_em TEXT NOT NULL,
            ultima_atividade TEXT NOT NULL,
            fim_em TEXT,
            motivo_fim TEXT,
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id)
        )
    """)
    colunas_sessoes = {
        linha["name"] for linha in cursor.execute(
            "PRAGMA table_info(usuario_sessoes)"
        ).fetchall()
    }
    if "usuario_nome" not in colunas_sessoes:
        cursor.execute(
            "ALTER TABLE usuario_sessoes ADD COLUMN usuario_nome TEXT NOT NULL DEFAULT ''"
        )
    cursor.execute("""
        UPDATE usuario_sessoes
        SET usuario_nome = COALESCE((
            SELECT nome FROM usuarios WHERE usuarios.id = usuario_sessoes.usuario_id
        ), 'Usuário removido')
        WHERE usuario_nome = ''
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_usuario_sessoes_empresa_inicio
        ON usuario_sessoes (empresa_id, inicio_em DESC)
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_usuarios_colaborador_unico
        ON usuarios (empresa_id, colaborador_id)
        WHERE colaborador_id IS NOT NULL
    """)



    # Cadastro de colaboradores e resumo mensal de ponto
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS colaboradores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            documento TEXT,
            cargo TEXT NOT NULL,
            data_admissao TEXT,
            telefone TEXT,
            tipo_contratacao TEXT,
            remuneracao_mensal REAL,
            situacao TEXT NOT NULL DEFAULT 'Ativo',
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id)
        )
    """)

    colunas_colaboradores = [
        coluna["name"]
        for coluna in cursor.execute(
            "PRAGMA table_info(colaboradores)"
        ).fetchall()
    ]
    if "comissionado" not in colunas_colaboradores:
        cursor.execute("""
            ALTER TABLE colaboradores
            ADD COLUMN comissionado INTEGER NOT NULL DEFAULT 0
        """)
    if "comissionado_locacao" not in colunas_colaboradores:
        cursor.execute("""
            ALTER TABLE colaboradores
            ADD COLUMN comissionado_locacao INTEGER NOT NULL DEFAULT 0
        """)
    if "tipo_contratacao" not in colunas_colaboradores:
        cursor.execute("""
            ALTER TABLE colaboradores
            ADD COLUMN tipo_contratacao TEXT
        """)
    if "remuneracao_mensal" not in colunas_colaboradores:
        cursor.execute("""
            ALTER TABLE colaboradores
            ADD COLUMN remuneracao_mensal REAL
        """)

    colunas_adicionais_colaboradores = {
        "nome_social": "TEXT",
        "rg": "TEXT",
        "orgao_emissor_rg": "TEXT",
        "uf_rg": "TEXT",
        "data_nascimento": "TEXT",
        "pis_pasep": "TEXT",
        "ctps_numero": "TEXT",
        "ctps_serie": "TEXT",
        "email_corporativo": "TEXT",
        "email_pessoal": "TEXT",
        "contato_emergencia_nome": "TEXT",
        "contato_emergencia_telefone": "TEXT",
        "cep": "TEXT",
        "logradouro": "TEXT",
        "numero_endereco": "TEXT",
        "complemento": "TEXT",
        "bairro": "TEXT",
        "cidade": "TEXT",
        "uf": "TEXT",
        "matricula": "TEXT",
        "departamento": "TEXT",
        "data_desligamento": "TEXT",
        "status_rh": "TEXT NOT NULL DEFAULT 'Ativo'",
        "banco": "TEXT",
        "agencia": "TEXT",
        "conta": "TEXT",
        "chave_pix": "TEXT",
        "cnpj_pj": "TEXT",
    }
    for nome_coluna, tipo_coluna in colunas_adicionais_colaboradores.items():
        if nome_coluna not in colunas_colaboradores:
            cursor.execute(
                f"ALTER TABLE colaboradores ADD COLUMN {nome_coluna} {tipo_coluna}"
            )
    cursor.execute("""
        UPDATE colaboradores
        SET status_rh = 'Desligado'
        WHERE situacao = 'Inativo' AND status_rh = 'Ativo'
    """)

    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_colaboradores_matricula_unica
        ON colaboradores (empresa_id, matricula)
        WHERE matricula IS NOT NULL AND matricula != ''
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_configuracoes (
            empresa_id INTEGER PRIMARY KEY,
            percentual_comissao REAL,
            base_comissao TEXT NOT NULL DEFAULT 'empresa',
            percentual_comissao_locacao REAL,
            base_comissao_locacao TEXT NOT NULL DEFAULT 'empresa',
            FOREIGN KEY (empresa_id) REFERENCES empresas(id)
        )
    """)
    colunas_configuracao_rh = [
        coluna["name"]
        for coluna in cursor.execute("PRAGMA table_info(rh_configuracoes)").fetchall()
    ]
    if "base_comissao" not in colunas_configuracao_rh:
        cursor.execute("""
            ALTER TABLE rh_configuracoes
            ADD COLUMN base_comissao TEXT NOT NULL DEFAULT 'empresa'
        """)
    if "percentual_comissao_locacao" not in colunas_configuracao_rh:
        cursor.execute("""
            ALTER TABLE rh_configuracoes
            ADD COLUMN percentual_comissao_locacao REAL
        """)
    if "base_comissao_locacao" not in colunas_configuracao_rh:
        cursor.execute("""
            ALTER TABLE rh_configuracoes
            ADD COLUMN base_comissao_locacao TEXT NOT NULL DEFAULT 'empresa'
        """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_ponto (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            colaborador_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            horas_normais REAL NOT NULL DEFAULT 0,
            horas_extras REAL NOT NULL DEFAULT 0,
            faltas_horas REAL NOT NULL DEFAULT 0,
            atrasos_minutos INTEGER NOT NULL DEFAULT 0,
            observacoes TEXT,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (empresa_id, colaborador_id, competencia),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (colaborador_id) REFERENCES colaboradores(id)
        )
    """)

    colunas_rh_ponto = [
        coluna["name"]
        for coluna in cursor.execute("PRAGMA table_info(rh_ponto)").fetchall()
    ]
    if "enviado_escritorio_em" not in colunas_rh_ponto:
        cursor.execute("""
            ALTER TABLE rh_ponto
            ADD COLUMN enviado_escritorio_em TEXT
        """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_beneficios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            colaborador_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            vale_transporte REAL NOT NULL DEFAULT 0 CHECK (vale_transporte >= 0),
            vale_alimentacao REAL NOT NULL DEFAULT 0 CHECK (vale_alimentacao >= 0),
            observacoes TEXT,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (empresa_id, colaborador_id, competencia),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (colaborador_id) REFERENCES colaboradores(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_beneficios_lancamentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            tipo TEXT NOT NULL CHECK (
                tipo IN ('Vale-transporte', 'Vale-alimentação')
            ),
            conta_pagar_id INTEGER NOT NULL UNIQUE,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (empresa_id, competencia, tipo),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (conta_pagar_id) REFERENCES contas_pagar(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_beneficios_contas_pagar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            colaborador_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            tipo TEXT NOT NULL CHECK (
                tipo IN ('Vale-transporte', 'Vale-alimentação')
            ),
            conta_pagar_id INTEGER NOT NULL UNIQUE,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (empresa_id, colaborador_id, competencia, tipo),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (colaborador_id) REFERENCES colaboradores(id),
            FOREIGN KEY (conta_pagar_id) REFERENCES contas_pagar(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_holerites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            colaborador_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            nome_arquivo TEXT NOT NULL,
            caminho_arquivo TEXT NOT NULL,
            tamanho_bytes INTEGER NOT NULL DEFAULT 0,
            enviado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (empresa_id, colaborador_id, competencia),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (colaborador_id) REFERENCES colaboradores(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_pagamentos_salariais (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            colaborador_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            valor REAL NOT NULL CHECK (valor > 0),
            data_vencimento TEXT NOT NULL,
            observacoes TEXT,
            conta_pagar_id INTEGER NOT NULL UNIQUE,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (empresa_id, colaborador_id, competencia),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (colaborador_id) REFERENCES colaboradores(id),
            FOREIGN KEY (conta_pagar_id) REFERENCES contas_pagar(id)
        )
    """)

    # Tabela de vendas
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS vendas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            cliente_id INTEGER,
            data_venda TEXT NOT NULL,
            valor_total REAL NOT NULL DEFAULT 0,
            situacao TEXT NOT NULL DEFAULT 'Concluida',
            observacoes TEXT,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (cliente_id) REFERENCES clientes(id)
        )
    """)

    # Propostas comerciais: documentos comerciais sem emissão fiscal.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS propostas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            cliente_id INTEGER NOT NULL,
            vendedor_id INTEGER,
            numero TEXT NOT NULL,
            criada_em TEXT NOT NULL,
            validade TEXT,
            situacao TEXT NOT NULL DEFAULT 'Rascunho',
            valor_total REAL NOT NULL DEFAULT 0,
            condicoes TEXT,
            prazo_entrega TEXT,
            observacoes TEXT,
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (cliente_id) REFERENCES clientes(id),
            FOREIGN KEY (vendedor_id) REFERENCES colaboradores(id),
            UNIQUE (empresa_id, numero)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS itens_proposta (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            proposta_id INTEGER NOT NULL,
            produto_id INTEGER,
            descricao TEXT NOT NULL,
            quantidade REAL NOT NULL CHECK (quantidade > 0),
            preco_unitario REAL NOT NULL CHECK (preco_unitario >= 0),
            valor_total REAL NOT NULL CHECK (valor_total >= 0),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (proposta_id) REFERENCES propostas(id),
            FOREIGN KEY (produto_id) REFERENCES produtos(id)
        )
    """)

    colunas_propostas = {
        coluna["name"]
        for coluna in cursor.execute("PRAGMA table_info(propostas)").fetchall()
    }
    for coluna, tipo in (
        ("situacao_financeira", "TEXT NOT NULL DEFAULT 'Aguardando análise'"),
        ("condicoes_aprovadas", "TEXT"),
        ("financeiro_responsavel", "TEXT"),
        ("financeiro_decidido_em", "TEXT"),
        ("etapa_logistica", "TEXT"),
        ("transportadora", "TEXT"),
        ("codigo_rastreamento", "TEXT"),
        ("data_despacho", "TEXT"),
    ):
        if coluna not in colunas_propostas:
            cursor.execute(f"ALTER TABLE propostas ADD COLUMN {coluna} {tipo}")

    colunas_itens_proposta = {
        coluna["name"]
        for coluna in cursor.execute("PRAGMA table_info(itens_proposta)").fetchall()
    }
    if "preco_referencia" not in colunas_itens_proposta:
        cursor.execute(
            "ALTER TABLE itens_proposta ADD COLUMN preco_referencia REAL NOT NULL DEFAULT 0"
        )
    if "desconto_percentual" not in colunas_itens_proposta:
        cursor.execute(
            "ALTER TABLE itens_proposta ADD COLUMN desconto_percentual REAL NOT NULL DEFAULT 0"
        )

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS metas_comerciais (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            vendas_meta_1 REAL NOT NULL DEFAULT 0,
            vendas_meta_2 REAL NOT NULL DEFAULT 0,
            vendas_meta_3 REAL NOT NULL DEFAULT 0,
            locacoes_meta_1 REAL NOT NULL DEFAULT 0,
            locacoes_meta_2 REAL NOT NULL DEFAULT 0,
            locacoes_meta_3 REAL NOT NULL DEFAULT 0,
            atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (empresa_id, competencia),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id)
        )
    """)


    colunas_vendas = [
        coluna["name"]
        for coluna in cursor.execute(
            "PRAGMA table_info(vendas)"
        ).fetchall()
    ]
    if "vendedor_id" not in colunas_vendas:
        cursor.execute("ALTER TABLE vendas ADD COLUMN vendedor_id INTEGER")

    # Tabela de itens das vendas
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS itens_venda (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            venda_id INTEGER NOT NULL,
            produto_id INTEGER NOT NULL,
            quantidade INTEGER NOT NULL CHECK (quantidade > 0),
            preco_unitario REAL NOT NULL CHECK (preco_unitario >= 0),
            valor_total REAL NOT NULL CHECK (valor_total >= 0),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (venda_id) REFERENCES vendas(id),
            FOREIGN KEY (produto_id) REFERENCES produtos(id)
        )
    """)



    cursor.execute("""
        CREATE TABLE IF NOT EXISTS comissoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            venda_id INTEGER NOT NULL,
            colaborador_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            percentual REAL NOT NULL,
            valor REAL NOT NULL,
            situacao TEXT NOT NULL DEFAULT 'Pendente de conferência',
            conta_pagar_id INTEGER,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (empresa_id, venda_id),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (venda_id) REFERENCES vendas(id),
            FOREIGN KEY (colaborador_id) REFERENCES colaboradores(id)
        )
    """)

    colunas_comissoes = [
        coluna["name"]
        for coluna in cursor.execute(
            "PRAGMA table_info(comissoes)"
        ).fetchall()
    ]
    if "fechamento_id" not in colunas_comissoes:
        cursor.execute("ALTER TABLE comissoes ADD COLUMN fechamento_id INTEGER")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_comissoes_itens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            colaborador_id INTEGER NOT NULL,
            origem TEXT NOT NULL CHECK (
                origem IN ('vendas_empresa', 'locacoes_empresa')
            ),
            venda_id INTEGER,
            locacao_id INTEGER,
            competencia TEXT NOT NULL,
            percentual REAL NOT NULL,
            valor REAL NOT NULL,
            situacao TEXT NOT NULL DEFAULT 'Pendente de conferência',
            fechamento_id INTEGER,
            conta_pagar_id INTEGER,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            CHECK (
                (origem = 'vendas_empresa' AND venda_id IS NOT NULL AND locacao_id IS NULL)
                OR (origem = 'locacoes_empresa' AND locacao_id IS NOT NULL AND venda_id IS NULL)
            ),
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (colaborador_id) REFERENCES colaboradores(id),
            FOREIGN KEY (venda_id) REFERENCES vendas(id),
            FOREIGN KEY (locacao_id) REFERENCES locacoes(id),
            FOREIGN KEY (fechamento_id) REFERENCES rh_comissoes_fechamentos(id),
            FOREIGN KEY (conta_pagar_id) REFERENCES contas_pagar(id)
        )
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_rh_comissoes_venda_funcionario
        ON rh_comissoes_itens (empresa_id, venda_id, colaborador_id)
        WHERE venda_id IS NOT NULL
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_rh_comissoes_locacao_funcionario
        ON rh_comissoes_itens (empresa_id, locacao_id, colaborador_id)
        WHERE locacao_id IS NOT NULL
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rh_comissoes_fechamentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            colaborador_id INTEGER NOT NULL,
            competencia TEXT NOT NULL,
            valor REAL NOT NULL CHECK (valor >= 0),
            quantidade_vendas INTEGER NOT NULL DEFAULT 0,
            situacao TEXT NOT NULL DEFAULT 'Conferida',
            conta_pagar_id INTEGER,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            origem_comissao TEXT NOT NULL DEFAULT 'vendas_individual',
            FOREIGN KEY (empresa_id) REFERENCES empresas(id),
            FOREIGN KEY (colaborador_id) REFERENCES colaboradores(id),
            FOREIGN KEY (conta_pagar_id) REFERENCES contas_pagar(id)
        )
    """)
    colunas_fechamento_comissoes = [
        coluna["name"]
        for coluna in cursor.execute(
            "PRAGMA table_info(rh_comissoes_fechamentos)"
        ).fetchall()
    ]
    if "origem_comissao" not in colunas_fechamento_comissoes:
        cursor.execute("""
            ALTER TABLE rh_comissoes_fechamentos
            ADD COLUMN origem_comissao TEXT NOT NULL DEFAULT 'vendas_individual'
        """)


    conexao.commit()
    conexao.close()



if __name__ == "__main__":
    criar_tabelas()
    print("Banco de dados do SGF Industrial criado com sucesso!")
