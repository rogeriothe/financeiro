from __future__ import annotations

import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ativos.models import Asset, AssetDocument
from ativos.services.danfe import build_danfe
from ativos.services.nfe import InvalidXML, read_nfe

KEY = "35261212345678000195550010000012341000012345"
NFE_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <NFe>
    <infNFe Id="NFe{KEY}" versao="4.00">
      <ide>
        <natOp>Venda de mercadoria</natOp><mod>55</mod><serie>1</serie>
        <nNF>1234</nNF><dhEmi>2026-12-01T10:30:00-03:00</dhEmi><tpNF>1</tpNF>
      </ide>
      <emit>
        <CNPJ>12345678000195</CNPJ><xNome>Loja Exemplo Ltda</xNome>
        <xFant>Loja X</xFant>
        <enderEmit>
          <xLgr>Rua A</xLgr><nro>10</nro><xBairro>Centro</xBairro>
          <xMun>São Paulo</xMun><UF>SP</UF><CEP>01000000</CEP>
        </enderEmit>
        <IE>111222333444</IE>
      </emit>
      <dest>
        <CPF>12345678909</CPF><xNome>Fulano &amp; Cia</xNome>
        <enderDest><xLgr>Rua B</xLgr><nro>5</nro><xMun>Campinas</xMun>
        <UF>SP</UF></enderDest>
      </dest>
      <det nItem="1">
        <prod>
          <cProd>GEL480</cProd><xProd>Geladeira Frost Free 480L</xProd>
          <NCM>84181000</NCM><CFOP>5102</CFOP><uCom>UN</uCom>
          <qCom>1.0000</qCom><vUnCom>3999.9000000000</vUnCom><vProd>3999.90</vProd>
        </prod>
      </det>
      <total><ICMSTot><vProd>3999.90</vProd><vNF>3999.90</vNF></ICMSTot></total>
      <transp><modFrete>0</modFrete></transp>
      <pag><detPag><tPag>03</tPag><vPag>3999.90</vPag></detPag></pag>
      <infAdic><infCpl>Garantia de 12 meses.</infCpl></infAdic>
    </infNFe>
  </NFe>
  <protNFe versao="4.00">
    <infProt>
      <chNFe>{KEY}</chNFe><dhRecbto>2026-12-01T10:31:00-03:00</dhRecbto>
      <nProt>135260000000001</nProt><cStat>100</cStat>
      <xMotivo>Autorizado o uso da NF-e</xMotivo>
    </infProt>
  </protNFe>
</nfeProc>
""".encode()

MEDIA = tempfile.mkdtemp(prefix="ativos-nfe-tests-")


def _xml(content: bytes = NFE_XML, name: str = "nota.xml") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="text/xml")


class ReadNFeTests(SimpleTestCase):
    def test_reads_authorized_nfe(self) -> None:
        nfe = read_nfe(NFE_XML)
        self.assertEqual(nfe.access_key, KEY)
        self.assertEqual((nfe.number, nfe.series, nfe.label), ("1234", "1", "NF-e"))
        self.assertEqual(nfe.issuer.document, "12.345.678/0001-95")
        self.assertEqual(nfe.recipient.name, "Fulano & Cia")
        self.assertEqual(nfe.items[0].total, Decimal("3999.90"))
        self.assertEqual(nfe.totals["vNF"], Decimal("3999.90"))
        self.assertEqual(nfe.payments[0].method, "Cartão de crédito")
        self.assertEqual(nfe.protocol, "135260000000001")

    def test_other_xml_is_not_nfe(self) -> None:
        self.assertIsNone(read_nfe(b"<catalogo><item/></catalogo>"))

    def test_rejects_invalid_xml_and_entities(self) -> None:
        with self.assertRaises(InvalidXML):
            read_nfe(b"<nfe><aberto>")
        with self.assertRaises(InvalidXML):
            read_nfe(b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')

    def test_builds_pdf(self) -> None:
        pdf = build_danfe(read_nfe(NFE_XML))
        self.assertTrue(pdf.startswith(b"%PDF"))


@override_settings(MEDIA_ROOT=MEDIA)
class NFeDocumentViewTests(TestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))
        self.asset = Asset.objects.create(
            name="Geladeira", purchase_date=timezone.localdate()
        )

    def _upload(self, *files: SimpleUploadedFile, **data: str):
        return self.client.post(
            reverse("ativos:document_create", args=[self.asset.pk]),
            {"kind": "outro", "files": list(files), **data},
            follow=True,
        )

    def test_upload_nfe_xml_with_pdf(self) -> None:
        pdf = SimpleUploadedFile("nota.pdf", b"%PDF-1.4", "application/pdf")
        response = self._upload(_xml(), pdf)
        nfe_doc = AssetDocument.objects.get(original_filename="nota.xml")
        self.assertEqual(nfe_doc.nfe_key, KEY)
        self.assertEqual(nfe_doc.kind, "nota_fiscal")
        self.assertEqual(nfe_doc.title, "NF-e 1234 · Loja X")
        self.assertFalse(AssetDocument.objects.get(original_filename="nota.pdf").is_nfe)
        self.assertContains(
            response, reverse("ativos:document_danfe", args=[self.asset.pk, nfe_doc.pk])
        )

    def test_danfe_view_returns_pdf(self) -> None:
        self._upload(_xml())
        document = AssetDocument.objects.get()
        response = self.client.get(
            reverse("ativos:document_danfe", args=[self.asset.pk, document.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("inline", response["Content-Disposition"])
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_plain_xml_is_kept_without_danfe(self) -> None:
        self._upload(_xml(b"<catalogo/>", "catalogo.xml"))
        document = AssetDocument.objects.get()
        self.assertFalse(document.is_nfe)
        self.assertEqual(document.kind, "outro")
        response = self.client.get(
            reverse("ativos:document_danfe", args=[self.asset.pk, document.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_malformed_xml_is_rejected(self) -> None:
        self._upload(_xml(b"<nfe><aberto>", "quebrado.xml"))
        self.assertFalse(AssetDocument.objects.exists())
