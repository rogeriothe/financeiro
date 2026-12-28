from __future__ import annotations

import re
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ativos.models import Asset, AssetDocument
from ativos.services.fiscal import InvalidXML, identify, read_purchase, render_pdf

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

NFCE_KEY = KEY[:20] + "65" + KEY[22:]
NFCE_XML = NFE_XML.replace(KEY.encode(), NFCE_KEY.encode()).replace(
    b"<mod>55</mod>", b"<mod>65</mod>"
)
NFSE_KEY = "35503082123456780001950000000000012345678901234567"
NFSE_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<NFSe xmlns="http://www.sped.fazenda.gov.br/nfse" versao="1.00">
  <infNFSe Id="NFS{NFSE_KEY}">
    <xLocEmi>Campinas</xLocEmi><nNFSe>12345</nNFSe><cStat>100</cStat>
    <dhProc>2026-12-01T10:00:00-03:00</dhProc>
    <emit><CNPJ>12345678000195</CNPJ><xNome>Instala Tudo Ltda</xNome></emit>
    <valores><vLiq>350.00</vLiq></valores>
    <DPS versao="1.00"><infDPS Id="DPS355030821234567800019500001000000000012345">
      <tpAmb>1</tpAmb><dhEmi>2026-12-01T09:00:00-03:00</dhEmi><serie>1</serie>
      <nDPS>12345</nDPS><dCompet>2026-12-01</dCompet>
      <prest><CNPJ>12345678000195</CNPJ><xNome>Instala Tudo Ltda</xNome></prest>
      <serv><cServ><xDescServ>Instalação de ar-condicionado</xDescServ></cServ></serv>
      <valores><vServPrest><vServ>350.00</vServ></vServPrest></valores>
    </infDPS></DPS>
  </infNFSe>
</NFSe>
""".encode()

MEDIA = tempfile.mkdtemp(prefix="ativos-fiscal-tests-")


def _xml(content: bytes = NFE_XML, name: str = "nota.xml") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="text/xml")


class IdentifyTests(SimpleTestCase):
    def test_identifies_each_invoice_type(self) -> None:
        cases = [
            (NFE_XML, "nfe", KEY, "NF-e 1234 · Loja X"),
            (NFCE_XML, "nfce", NFCE_KEY, "NFC-e 1234 · Loja X"),
            (NFSE_XML, "nfse", NFSE_KEY, "NFS-e 12345 · Instala Tudo Ltda"),
        ]
        for xml, fiscal_type, key, title in cases:
            with self.subTest(fiscal_type):
                document = identify(xml)
                self.assertEqual(
                    (document.type, document.key, document.title),
                    (fiscal_type, key, title),
                )

    def test_other_xml_is_not_an_invoice(self) -> None:
        self.assertIsNone(identify(b"<catalogo><item/></catalogo>"))
        self.assertIsNone(
            identify(b'<NFe xmlns="http://www.portalfiscal.inf.br/nfe"/>')
        )

    def test_rejects_invalid_xml_and_entities(self) -> None:
        with self.assertRaises(InvalidXML):
            identify(b"<nfe><aberto>")
        with self.assertRaises(InvalidXML):
            identify(b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')
        with self.assertRaises(InvalidXML):
            render_pdf(b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>', "nfe")

    def test_renders_pdf_for_each_type(self) -> None:
        for xml, fiscal_type in (
            (NFE_XML, "nfe"),
            (NFCE_XML, "nfce"),
            (NFSE_XML, "nfse"),
        ):
            with self.subTest(fiscal_type):
                self.assertTrue(render_pdf(xml, fiscal_type).startswith(b"%PDF"))

    def test_renders_pdf_from_indented_xml(self) -> None:
        # XML formatado em editor: "<modFrete>\n    0\n  </modFrete>".
        for xml, fiscal_type in ((NFE_XML, "nfe"), (NFCE_XML, "nfce")):
            indented = re.sub(rb">([^<>\s][^<>]*)<", rb">\n    \1\n  <", xml)
            with self.subTest(fiscal_type):
                pdf = render_pdf(indented, fiscal_type)
                self.assertTrue(pdf.startswith(b"%PDF"))


@override_settings(MEDIA_ROOT=MEDIA)
class FiscalDocumentViewTests(TestCase):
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

    def _pdf_url(self, document: AssetDocument) -> str:
        return reverse("ativos:document_pdf", args=[self.asset.pk, document.pk])

    def test_upload_invoices_with_pdf(self) -> None:
        pdf = SimpleUploadedFile("nota.pdf", b"%PDF-1.4", "application/pdf")
        response = self._upload(
            _xml(), _xml(NFCE_XML, "cupom.xml"), _xml(NFSE_XML, "servico.xml"), pdf
        )
        nfe = AssetDocument.objects.get(original_filename="nota.xml")
        self.assertEqual((nfe.fiscal_type, nfe.fiscal_key), ("nfe", KEY))
        self.assertEqual(nfe.kind, "nota_fiscal")
        self.assertEqual(nfe.title, "NF-e 1234 · Loja X")
        nfse = AssetDocument.objects.get(original_filename="servico.xml")
        self.assertEqual((nfse.fiscal_type, nfse.fiscal_key), ("nfse", NFSE_KEY))
        self.assertFalse(
            AssetDocument.objects.get(original_filename="nota.pdf").is_fiscal
        )
        self.assertContains(response, self._pdf_url(nfe))
        self.assertContains(response, "NFS-e")

    def test_pdf_view_for_each_type(self) -> None:
        self._upload(_xml(), _xml(NFCE_XML, "cupom.xml"), _xml(NFSE_XML, "servico.xml"))
        for document in AssetDocument.objects.all():
            with self.subTest(document.fiscal_type):
                response = self.client.get(self._pdf_url(document))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertIn("inline", response["Content-Disposition"])
                self.assertTrue(response.content.startswith(b"%PDF"))

    def test_plain_xml_is_kept_without_pdf(self) -> None:
        self._upload(_xml(b"<catalogo/>", "catalogo.xml"))
        document = AssetDocument.objects.get()
        self.assertFalse(document.is_fiscal)
        self.assertEqual(document.kind, "outro")
        self.assertEqual(self.client.get(self._pdf_url(document)).status_code, 404)

    def test_broken_invoice_xml_gives_404(self) -> None:
        document = AssetDocument.objects.create(
            asset=self.asset,
            file=_xml(b"<x/>", "nota.xml"),
            fiscal_type="nfse",
            fiscal_key=NFSE_KEY,
        )
        self.assertEqual(self.client.get(self._pdf_url(document)).status_code, 404)

    def test_malformed_xml_is_rejected(self) -> None:
        self._upload(_xml(b"<nfe><aberto>", "quebrado.xml"))
        self.assertFalse(AssetDocument.objects.exists())


TWO_ITEMS_XML = NFE_XML.replace(
    b"</det>",
    b"""</det>
      <det nItem="2">
        <prod>
          <cProd>CAB</cProd><xProd>Cabo de energia</xProd>
          <qCom>1.0000</qCom><vUnCom>49.90</vUnCom><vProd>49.90</vProd>
        </prod>
      </det>""",
    1,
)


class ReadPurchaseTests(SimpleTestCase):
    def test_reads_nfe_purchase(self) -> None:
        purchase = read_purchase(NFE_XML)
        self.assertEqual(purchase.name, "Geladeira Frost Free 480L")
        self.assertEqual(purchase.store, "Loja X")
        self.assertEqual(purchase.purchase_date.isoformat(), "2026-12-01")
        self.assertEqual(str(purchase.value), "3999.90")
        self.assertEqual(purchase.warranty_months, 12)
        self.assertIn(KEY, purchase.notes)

    def test_most_valuable_item_is_the_asset(self) -> None:
        purchase = read_purchase(TWO_ITEMS_XML)
        self.assertEqual(purchase.name, "Geladeira Frost Free 480L")
        self.assertIn("- Cabo de energia (R$ 49.90)", purchase.notes)

    def test_reads_nfse_service(self) -> None:
        purchase = read_purchase(NFSE_XML)
        self.assertEqual(purchase.name, "Instalação de ar-condicionado")
        self.assertEqual(str(purchase.value), "350.00")
        self.assertEqual(purchase.warranty_months, 0)

    def test_other_xml_is_none(self) -> None:
        self.assertIsNone(read_purchase(b"<catalogo/>"))


@override_settings(MEDIA_ROOT=MEDIA)
class ImportXmlViewTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))
        self.url = reverse("ativos:asset_import_xml")

    def test_creates_asset_with_invoice_attached(self) -> None:
        response = self.client.post(self.url, {"file": _xml()})
        asset = Asset.objects.get()
        self.assertRedirects(response, reverse("ativos:detail", args=[asset.pk]))
        self.assertEqual(asset.name, "Geladeira Frost Free 480L")
        self.assertEqual(asset.store, "Loja X")
        self.assertEqual(asset.warranty_months, 12)
        document = asset.documents.get()
        self.assertEqual((document.kind, document.fiscal_key), ("nota_fiscal", KEY))

    def test_same_invoice_twice_does_not_duplicate(self) -> None:
        self.client.post(self.url, {"file": _xml()})
        response = self.client.post(self.url, {"file": _xml()})
        asset = Asset.objects.get()
        self.assertRedirects(response, reverse("ativos:detail", args=[asset.pk]))

    def test_rejects_xml_that_is_not_an_invoice(self) -> None:
        self.client.post(self.url, {"file": _xml(b"<catalogo/>")})
        self.client.post(
            self.url,
            {"file": SimpleUploadedFile("nota.pdf", b"%PDF-1.4", "application/pdf")},
        )
        self.client.post(self.url, {})
        self.assertFalse(Asset.objects.exists())
