from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cartao.models import Cartao, Gasto
from cartao.services import parcelas_da_compra
from core.models import Category
from entries.models import CostCenter

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}


def _dt(year: int, month: int, day: int, hour: int = 10) -> datetime:
    return timezone.make_aware(datetime(year, month, day, hour, 0))


@override_settings(STORAGES=STORAGES)
class RevisaoBase(TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(
            username="tester", password="senha-forte-123"
        )
        self.client.force_login(self.user)
        self.fallback = Category.objects.create(description="-- definir depois --")
        self.mercado = Category.objects.create(description="Mercado")
        self.casa = CostCenter.objects.create(description="Casa")
        self.cartao = Cartao.objects.create(
            nome_apelido="Inter",
            dia_fechamento=15,
            dia_vencimento=22,
            limite_total=Decimal("4000.00"),
        )
        self.outro_cartao = Cartao.objects.create(
            nome_apelido="Nubank",
            dia_fechamento=5,
            dia_vencimento=12,
            limite_total=Decimal("2000.00"),
        )
        self.url = reverse("cartao:gasto_revisao")

    def _gasto(self, **kwargs) -> Gasto:
        values = {
            "cartao": self.cartao,
            "categoria": self.fallback,
            "descricao": "Loja",
            "data_compra": _dt(2026, 1, 10),
            "valor_total": Decimal("100.00"),
        }
        values.update(kwargs)
        return Gasto.objects.create(**values)

    def _parcelas(self, total: int = 3, **kwargs) -> list[Gasto]:
        return [
            self._gasto(
                descricao="LOJA PARCELADA",
                valor_total=Decimal("50.00"),
                parcela_atual=numero,
                total_parcelas=total,
                parcela_avulsa=True,
                **kwargs,
            )
            for numero in range(1, total + 1)
        ]

    def _post(self, gasto: Gasto, **extra) -> dict:
        data = {
            "gasto": gasto.pk,
            "cartao": gasto.cartao_id,
            "categoria": self.mercado.pk,
            "cost_center": self.casa.pk,
            "data_compra": timezone.localtime(gasto.data_compra).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "descricao": gasto.descricao,
            "valor_total": str(gasto.valor_total),
            "parcela_atual": gasto.parcela_atual,
            "total_parcelas": gasto.total_parcelas,
            "observacao": "Revisado",
            "acao": "salvar",
        }
        data.update(extra)
        return data


class FilaRevisaoTests(RevisaoBase):
    def test_fila_exclui_conciliados_e_ordena_por_data(self) -> None:
        recente = self._gasto(descricao="Recente", data_compra=_dt(2026, 1, 12))
        antigo = self._gasto(descricao="Antigo", data_compra=_dt(2026, 1, 2))
        self._gasto(descricao="Feito", data_compra=_dt(2026, 1, 1), conciliado=True)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["gasto"], antigo)
        self.assertEqual(response.context["total_fila"], 2)
        self.assertEqual(response.context["posicao"], 1)
        self.assertEqual(response.context["anterior_url"], "")
        self.assertIn(f"gasto={recente.pk}", response.context["proximo_url"])

    def test_navega_para_gasto_e_calcula_vizinhos(self) -> None:
        primeiro = self._gasto(data_compra=_dt(2026, 1, 1))
        segundo = self._gasto(data_compra=_dt(2026, 1, 2))
        terceiro = self._gasto(data_compra=_dt(2026, 1, 3))

        response = self.client.get(self.url, {"gasto": segundo.pk})

        self.assertEqual(response.context["gasto"], segundo)
        self.assertEqual(response.context["posicao"], 2)
        self.assertIn(f"gasto={primeiro.pk}", response.context["anterior_url"])
        self.assertIn(f"gasto={terceiro.pk}", response.context["proximo_url"])

    def test_filtros_de_cartao_e_competencia(self) -> None:
        self._gasto(cartao=self.outro_cartao, data_compra=_dt(2026, 1, 1))
        fevereiro = self._gasto(data_compra=_dt(2026, 1, 20))  # fecha dia 15
        self._gasto(data_compra=_dt(2026, 1, 3))

        response = self.client.get(
            self.url, {"cartao": self.cartao.pk, "competencia": "02/2026"}
        )

        self.assertEqual(response.context["gasto"], fevereiro)
        self.assertEqual(response.context["total_fila"], 1)
        self.assertIn(f"cartao={self.cartao.pk}", response.context["gastos_url"])

    def test_fila_vazia(self) -> None:
        self._gasto(conciliado=True)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["gasto"])
        self.assertContains(response, "Nenhum gasto pendente de conciliação")


class SalvarRevisaoTests(RevisaoBase):
    def test_salvar_mantem_na_fila_e_volta_ao_mesmo_gasto(self) -> None:
        gasto = self._gasto()

        response = self.client.post(self.url, self._post(gasto))

        gasto.refresh_from_db()
        self.assertFalse(gasto.conciliado)
        self.assertEqual(gasto.categoria, self.mercado)
        self.assertEqual(gasto.observacao, "Revisado")
        self.assertRedirects(response, f"{self.url}?gasto={gasto.pk}")

    def test_conciliar_marca_e_avanca_preservando_filtros(self) -> None:
        primeiro = self._gasto(data_compra=_dt(2026, 1, 1))
        segundo = self._gasto(data_compra=_dt(2026, 1, 2))

        response = self.client.post(
            self.url,
            self._post(
                primeiro, acao="conciliar", filtro_cartao=self.cartao.pk
            ),
        )

        primeiro.refresh_from_db()
        self.assertTrue(primeiro.conciliado)
        self.assertRedirects(
            response, f"{self.url}?cartao={self.cartao.pk}&gasto={segundo.pk}"
        )

    def test_conciliar_ultimo_vai_para_fila_vazia(self) -> None:
        gasto = self._gasto()

        response = self.client.post(self.url, self._post(gasto, acao="conciliar"))

        self.assertRedirects(response, self.url)

    def test_form_invalido_retorna_400(self) -> None:
        gasto = self._gasto()

        response = self.client.post(self.url, self._post(gasto, valor_total="0"))

        self.assertEqual(response.status_code, 400)
        gasto.refresh_from_db()
        self.assertEqual(gasto.categoria, self.fallback)

    def test_aplicar_parcelas_atualiza_todas_inclusive_conciliadas(self) -> None:
        primeira, segunda, terceira = self._parcelas()
        terceira.conciliado = True
        terceira.save()

        self.client.post(
            self.url, self._post(primeira, aplicar_parcelas="1", acao="conciliar")
        )

        for parcela in (primeira, segunda, terceira):
            parcela.refresh_from_db()
            self.assertEqual(parcela.categoria, self.mercado)
            self.assertEqual(parcela.cost_center, self.casa)
            self.assertEqual(parcela.observacao, "Revisado")
            self.assertEqual(parcela.valor_total, Decimal("50.00"))
        self.assertTrue(primeira.conciliado)
        self.assertTrue(segunda.conciliado)
        self.assertEqual(segunda.parcela_atual, 2)

    def test_conciliar_parcelas_reusa_descricao_e_pula_na_fila(self) -> None:
        primeira, segunda, terceira = self._parcelas()
        depois = self._gasto(descricao="Depois", data_compra=_dt(2026, 1, 20))

        response = self.client.post(
            self.url,
            self._post(
                primeira,
                descricao="Loja de móveis",
                aplicar_parcelas="1",
                acao="conciliar",
            ),
        )

        self.assertRedirects(response, f"{self.url}?gasto={depois.pk}")
        for parcela in (primeira, segunda, terceira):
            parcela.refresh_from_db()
            self.assertEqual(parcela.descricao, "Loja de móveis")
            self.assertEqual(parcela.descricao_fatura, "LOJA PARCELADA")
            self.assertTrue(parcela.conciliado)
        # Renomeadas, as parcelas continuam se achando.
        self.assertEqual(parcelas_da_compra(segunda), [primeira, terceira])

    def test_salvar_aplicando_nao_concilia_as_outras(self) -> None:
        primeira, segunda, _ = self._parcelas()

        self.client.post(
            self.url,
            self._post(primeira, descricao="Loja de móveis", aplicar_parcelas="1"),
        )

        segunda.refresh_from_db()
        self.assertEqual(segunda.descricao, "Loja de móveis")
        self.assertFalse(segunda.conciliado)

    def test_sem_flag_nao_altera_outras_parcelas(self) -> None:
        primeira, segunda, _ = self._parcelas()

        self.client.post(self.url, self._post(primeira))

        segunda.refresh_from_db()
        self.assertEqual(segunda.categoria, self.fallback)
        self.assertEqual(segunda.observacao, "")

    def test_aplicar_com_descricao_editada_usa_estado_salvo(self) -> None:
        primeira, segunda, _ = self._parcelas()

        self.client.post(
            self.url,
            self._post(primeira, descricao="Loja renomeada", aplicar_parcelas="1"),
        )

        segunda.refresh_from_db()
        self.assertEqual(segunda.categoria, self.mercado)
        self.assertEqual(segunda.descricao, "Loja renomeada")


class ParcelasDaCompraTests(RevisaoBase):
    def test_acha_parcelas_pela_assinatura(self) -> None:
        primeira, segunda, terceira = self._parcelas()
        # Mesma data, outro valor, outro cartão, descrição diferente: outras compras.
        self._gasto(
            descricao="LOJA PARCELADA",
            valor_total=Decimal("70.00"),
            parcela_atual=2,
            total_parcelas=3,
            parcela_avulsa=True,
        )
        self._gasto(
            cartao=self.outro_cartao,
            descricao="LOJA PARCELADA",
            valor_total=Decimal("50.00"),
            parcela_atual=2,
            total_parcelas=3,
            parcela_avulsa=True,
        )
        self._gasto(
            descricao="OUTRA LOJA",
            valor_total=Decimal("50.00"),
            parcela_atual=2,
            total_parcelas=3,
            parcela_avulsa=True,
        )

        self.assertEqual(parcelas_da_compra(segunda), [primeira, terceira])

    def test_descricao_com_numero_da_parcela_e_acento(self) -> None:
        primeira = self._gasto(
            descricao="Padaria São João 01/02",
            valor_total=Decimal("20.00"),
            total_parcelas=2,
            parcela_avulsa=True,
        )
        segunda = self._gasto(
            descricao="PADARIA SAO JOAO",
            valor_total=Decimal("20.00"),
            parcela_atual=2,
            total_parcelas=2,
            parcela_avulsa=True,
        )

        self.assertEqual(parcelas_da_compra(primeira), [segunda])

    def test_compra_a_vista_nao_tem_parcelas(self) -> None:
        gasto = self._gasto()
        self._gasto()

        self.assertEqual(parcelas_da_compra(gasto), [])


class GastoListCardsTests(RevisaoBase):
    def test_cards_seguem_os_filtros(self) -> None:
        self._gasto(valor_total=Decimal("100.00"))
        self._gasto(cartao=self.outro_cartao, valor_total=Decimal("30.00"))

        todos = self.client.get(reverse("cartao:gasto_list")).context
        filtrado = self.client.get(
            reverse("cartao:gasto_list"), {"cartao": self.outro_cartao.pk}
        ).context

        self.assertEqual(todos["limite_total"], Decimal("6000.00"))
        self.assertEqual(todos["limite_utilizado"], Decimal("130.00"))
        self.assertEqual(filtrado["limite_total"], Decimal("2000.00"))
        self.assertEqual(filtrado["limite_utilizado"], Decimal("30.00"))
        self.assertEqual(filtrado["total_filtered_valor"], Decimal("30.00"))

    def test_competencia_soma_so_a_parcela_do_mes(self) -> None:
        # Gasto manual: R$ 300 em 3x projeta R$ 100 por competência.
        self._gasto(valor_total=Decimal("300.00"), total_parcelas=3)

        context = self.client.get(
            reverse("cartao:gasto_list"), {"competencia": "02/2026"}
        ).context

        self.assertEqual(context["total_filtered_valor"], Decimal("100.00"))
        self.assertEqual(context["limite_utilizado"], Decimal("100.00"))
