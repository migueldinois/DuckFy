from decimal import Decimal, InvalidOperation

from database.conexao import Conexao


class Transacao:
	VALOR_MAXIMO = Decimal("99999999.99")

	@staticmethod
	def obter_resumo_dashboard(id_usuario, inicio_mes, inicio_proximo_mes):
		conexao, cursor = Conexao.conectar()
		try:
			cursor.execute(
				"""
				SELECT
					COALESCE(SUM(CASE WHEN LOWER(tipo) = 'receita' THEN valor ELSE 0 END), 0) AS total_receitas,
					COALESCE(SUM(CASE WHEN LOWER(tipo) = 'despesa' THEN valor ELSE 0 END), 0) AS total_despesas
				FROM transacoes
				WHERE id_usuario = %s AND data_transacao >= %s AND data_transacao < %s
				""",
				(id_usuario, inicio_mes, inicio_proximo_mes)
			)
			totais = cursor.fetchone()

			cursor.execute(
				"""
				SELECT
					LOWER(t.tipo) AS tipo,
					COALESCE(c.nome, 'Sem categoria') AS categoria,
					COALESCE(c.emoji, '💸') AS emoji,
					c.cor AS cor,
					SUM(t.valor) AS total
				FROM transacoes t
				LEFT JOIN categorias c
					ON c.id_categoria = t.id_categoria
					AND (c.id_usuario = t.id_usuario OR c.id_usuario IS NULL)
				WHERE t.id_usuario = %s
					AND t.data_transacao >= %s AND t.data_transacao < %s
					AND LOWER(t.tipo) IN ('receita', 'despesa')
				GROUP BY LOWER(t.tipo), COALESCE(c.nome, 'Sem categoria'), c.emoji, c.cor
				ORDER BY total DESC
				""",
				(id_usuario, inicio_mes, inicio_proximo_mes)
			)
			categorias = cursor.fetchall()

			cursor.execute(
				"""
				SELECT
					t.descricao,
					t.valor,
					LOWER(t.tipo) AS tipo,
					DATE_FORMAT(t.data_transacao, '%d/%m/%Y') AS data_transacao,
					COALESCE(c.nome, 'Sem categoria') AS categoria,
					COALESCE(c.emoji, '💸') AS emoji
				FROM transacoes t
				LEFT JOIN categorias c
					ON c.id_categoria = t.id_categoria
					AND (c.id_usuario = t.id_usuario OR c.id_usuario IS NULL)
				WHERE t.id_usuario = %s
				ORDER BY t.data_transacao DESC, t.id_transacao DESC
				LIMIT 5
				""",
				(id_usuario,)
			)
			transacoes_recentes = cursor.fetchall()

			for item in categorias:
				item['total'] = float(item['total'] or 0)
			for item in transacoes_recentes:
				item['valor'] = float(item['valor'] or 0)

			return {
				'total_receitas': float(totais['total_receitas'] or 0),
				'total_despesas': float(totais['total_despesas'] or 0),
				'categorias': categorias,
				'transacoes_recentes': transacoes_recentes,
			}
		finally:
			cursor.close()
			conexao.close()

	@staticmethod
	def registrar(id_usuario, id_conta, id_categoria, descricao, valor, tipo, id_subcategoria=None):
		try:
			valor = Decimal(str(valor)).quantize(Decimal("0.01"))
		except (InvalidOperation, TypeError, ValueError):
			raise ValueError("Informe um valor válido.")

		if not valor.is_finite() or valor <= 0 or valor > Transacao.VALOR_MAXIMO:
			raise ValueError("O valor deve ser maior que zero e menor que R$ 100.000.000,00.")

		if tipo not in ("Receita", "Despesa"):
			raise ValueError("Tipo de lançamento inválido.")
		if id_categoria is not None and id_subcategoria is not None:
			raise ValueError("Selecione uma categoria ou uma subcategoria, não ambas.")

		conexao, cursor = Conexao.conectar()
		try:
			cursor.execute(
				"SELECT saldo_atual FROM contas_bancarias WHERE id_conta = %s AND id_usuario = %s FOR UPDATE",
				(id_conta, id_usuario)
			)
			conta = cursor.fetchone()
			if not conta:
				raise ValueError("A conta selecionada não é válida.")

			if id_subcategoria is not None:
				cursor.execute(
					"""
					SELECT sub.id_categoria
					FROM categorias sub
					INNER JOIN categorias pai
						ON pai.id_categoria = sub.id_categoria_0
					WHERE sub.id_categoria = %s
					  AND (sub.id_usuario = %s OR sub.id_usuario IS NULL)
					  AND (pai.id_usuario = %s OR pai.id_usuario IS NULL)
					  AND sub.id_categoria_0 IS NOT NULL
					  AND pai.id_categoria_0 IS NULL
					  AND LOWER(sub.tipo) = LOWER(%s)
					  AND LOWER(pai.tipo) = LOWER(%s)
					""",
					(id_subcategoria, id_usuario, id_usuario, tipo, tipo)
				)
				if not cursor.fetchone():
					raise ValueError("A subcategoria não corresponde ao tipo do lançamento.")
				id_categoria = id_subcategoria
			elif id_categoria is not None:
				cursor.execute(
					"""
					SELECT id_categoria FROM categorias
					WHERE id_categoria = %s
					  AND (id_usuario = %s OR id_usuario IS NULL)
					  AND id_categoria_0 IS NULL
					  AND LOWER(tipo) = LOWER(%s)
					""",
					(id_categoria, id_usuario, tipo)
				)
				if not cursor.fetchone():
					raise ValueError("A categoria não corresponde ao tipo do lançamento.")

			saldo_atual = Decimal(str(conta["saldo_atual"] or 0))
			if tipo == "Despesa":
				cursor.execute(
					"""
					SELECT COALESCE(SUM(rc.valor_alocado), 0) AS valor_alocado
					FROM reserva_contas rc
					INNER JOIN reserva_emergencia re ON re.id_reserva = rc.id_reserva
					WHERE rc.id_conta = %s AND re.id_usuario = %s
					""",
					(id_conta, id_usuario)
				)
				valor_alocado = Decimal(str(cursor.fetchone()["valor_alocado"] or 0))
				if saldo_atual - valor_alocado < valor:
					raise ValueError("Saldo disponível insuficiente para essa despesa.")
				novo_saldo = saldo_atual - valor
			else:
				novo_saldo = saldo_atual + valor
				if novo_saldo > Transacao.VALOR_MAXIMO:
					raise ValueError("O saldo da conta ultrapassaria o limite permitido.")

			cursor.execute(
				"""
				INSERT INTO transacoes
					(id_usuario, id_conta, id_categoria, descricao, valor, tipo, data_transacao)
				VALUES (%s, %s, %s, %s, %s, %s, CURDATE())
				""",
				(id_usuario, id_conta, id_categoria, descricao, valor, tipo)
			)
			cursor.execute(
				"UPDATE contas_bancarias SET saldo_atual = %s WHERE id_conta = %s AND id_usuario = %s",
				(novo_saldo, id_conta, id_usuario)
			)
			conexao.commit()
			return True
		except Exception:
			conexao.rollback()
			raise
		finally:
			cursor.close()
			conexao.close()
