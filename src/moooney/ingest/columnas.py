"""Cómo llaman los bancos a cada columna, por idioma. Se comparan sin acentos ni mayúsculas y sin la moneda del final.

Del más al menos concreto: gana el primero que aparezca y que contenga lo que dice. Para añadir un banco basta con escribir aquí
el nombre de su columna.
"""

from moooney.idioma import N_
from moooney.ingest.parse_santander import normalize_name

COLUMNAS = {"fecha": N_("Fecha"), "concepto": N_("Concepto"), "nombre": N_("Comercio o persona"), "tipo": N_("Tipo de movimiento"),
            "importe": N_("Importe"), "cargo": N_("Cargos (si van aparte)"), "abono": N_("Abonos (si van aparte)"), "saldo": N_("Saldo"),
            "sentido": N_("Suma o resta"), "comision": N_("Comisión aparte"), "fecha_valor": N_("Fecha valor"), "moneda": N_("Moneda"),
            "estado": N_("Estado")}

_NOMBRES = {
    "fecha": """
        fecha operación|fecha de operación|fecha de transacción|fecha transacción|f.operación|f. operativa|f.oper|f.oper.|f.op.|f. op.|fecha op.|oper|oper.|f. operación|fecha contable|fecha movimiento|fecha oper.|f. oper.|fecha mov.|fecha|completed date|booking date
        transaction date|date of transaction|trans date|tran date|posting date|posted date|date posted|date processed|run date|posted|book date|entry date|date|datetime|date operation|date de l'operation
        date de comptabilisation|date comptable|date d'opération|buchungstag|bu-tag|buchungsdatum|buchung|belegdatum|datum
        data operazione|data contabile|data movimento|data mov.|data lançamento|data do movimento|data operació|eragiketa data|data
        boekdatum|transactiedatum|datum verrichting|uitvoeringsdatum
        data księgowania|data operacji|data transakcji|datum zaúčtování|datum provedení|datum transakce|dátum zaúčtovania|dátum transakcie
        dátum|datum knjiženja|datum transakcije|datum izvršenja|tranzakció dátuma|könyvelés dátuma|könyvelés napja
        data tranzacției|data înregistrării|data procesării|дата на транзакция|дата на осчетоводяване|дата операции|дата транзакции
        дата совершения операции|дата обработки|дата|ημερομηνία συναλλαγής|ημερομηνία κίνησης|ημερομηνία|ημ/νία|ημ/νία συναλλαγής
        kirjauspäivä|kirjauspäivämäärä|päivämäärä|pvm|tapahtumapäivä|kuupäev|kande kuupäev|datums|darījuma datums|operacijos data
        bokföringsdag|bokföringsdatum|bokförd|bokförd dag|transaktionsdag|transaktionsdatum|bogføringsdato|bogført dato|bokføringsdato
        bokført dato|utført dato|dato|дата і час операції|дата і час|дата операції|işlem tarihi|tarih|started date|initial date|created""",
    "fecha_valor": """
        fecha valor|f.valor|f.val|f. val.|liq|liq.|f. valor|value date|date valeur|date de valeur|valutadatum|wertstellung|wert|data valuta|data valor|rentedatum
        data waluty|datum valuty|dátum valuty|datum valute|értéknap|data valutei|вальор|дата на вальор|valeur|ημερομηνία αξίας|arvopäivä
        maksupäivä|valutadag|valørdato|rentedato|balio data|valör|valuta""",
    "concepto": """
        concepto|descripción|detalle|description|transaction description|transactions|booking text|details|narrative|verwendungszweck|buchungsdetails
        buchungsinformationen|umsatzbeschreibung|transaktionsbeschreibung|libellé|libellé opération|libellé de l'opération|descrizione
        descrizione operazione|causale|descrição|descritivo|omschrijving|mededelingen|omschrijving-1|memo|concepte|descripció
        descrición|kontzeptua|opis operacji|opis transakcji|tytułem|tytuł|tytuł operacji|zpráva pro příjemce|zpráva|správa pre prijímateľa
        popis transakce|popis|opis plaćanja|opis transakcije|opis|namen|namen plačila|közlemény|megnevezés|detalii tranzacție|descriere|detalii
        explicații|основание|описание на транзакция|описание операции|назначение платежа|описание|αιτιολογία|περιγραφή|viesti|selitys|selite
        selgitus|informācija saņēmējam|maksājuma mērķis|mokėjimo paskirtis|paskirtis|paaiškinimai|beskrivning|meddelande|rubrik|specifikation
        beskrivelse|forklaring|tekst|açıklama|histórico|remarque|notes|note|observaciones|payment reference|payment ref|деталі операції|деталі|призначення платежу|опис операції|label|reference|referencia|text
        transaction|transaction details|particulars|narration|activity|détails|détail des opérations|nature de l'opération|nature des opérations|operación
        descripción de la operación|detalle de la operación|vorgang|umsatztext|descrizione delle operazioni|descrição do movimento|histórico do movimento""",
    "nombre": """
        beneficiario|comercio|contraparte|payee|merchant|merchant name|beneficiary|counterparty|counterparty name|counteraccount name|partner name|name
        beguenstigter/zahlungspflichtiger|begünstigter/zahlungspflichtiger|auftraggeber/empfänger|zahlungsempfänger*in|zahlungsempfänger
        empfänger|contrepartie|naam / omschrijving|naam tegenpartij|tegenrekeninghouder|naam|handelaar|nadawca/odbiorca|nadawca / odbiorca
        dane kontrahenta|kontrahent|název protiúčtu|název účtu protistrany|názov protiúčtu|primatelj|prejemnik|partner neve|ellenoldali név
        beneficiar|контрагент|получател/наредител|saaja/maksaja|saajan nimi|saaja|maksaja|saaja/maksja|saaja/maksja nimi|saņēmējs/maksātājs
        maksātājs/saņēmējs|gavėjas / mokėtojas|mokėtojas/gavėjas|mottagare|modtager|mottaker""",
    "tipo": """
        movimiento|tipo de movimiento|tipo movimiento|tipo|transaction type|type|umsatzart|buchungstext|umsatztyp|type d'opération
        tipo operazione|mutatiesoort|betaalwijze|moviment|typ transakcji|rodzaj transakcji|typ transakce|kategorie transakce|typ transakcie
        vrsta transakcije|tranzakció típusa|forgalom típusa|tip tranzacție|вид транзакция|вид операции|tapahtumalaji|laji|tüüp|tips|tipas
        transaktionstyp|transaktionstype|transaksjonstype|işlem türü""",
    "importe": """
        net|net amount|netto|neto|importe|cantidad|monto|amount|transaction amount|betrag|buchungsbetrag|umsatz|montant|importo|montante
        valor|bedrag|mutatie|import|zenbatekoa|kwota operacji|kwota transakcji|kwota|zaúčtovaná částka|částka|suma|iznos|znesek
        tranzakció összege|összeg|sumă|сумма в валюте счета|сумма операции|сумма|сума в валюті картки|сума|ποσό συναλλαγής|ποσό|määrä|määrä euroa|summa
        belopp|beløb|beløp|işlem tutarı|tutar|value|gross|brut|brutto""",
    "cargo": """
        cargo|cargos|debe|débito|débitos|gastos|salidas|adeudos|debit|debit amount|paid out|money out|withdrawals|withdrawal|withdrawal amt
        debits|retiros|payments out|subtractions|chèques et débits|belastung|belastungen|zu ihren lasten|сума списання|soll|lastschrift|uscite|dare|addebiti|sorties|càrrec|gordailua|obciążenia|obciążenie|na vrub|isplata|duguje|breme|terhelés
        дебит|χρέωση|deebet|debets|debetas|uttag|расход|wydatki|ud|ut|ut fra konto|ut av konto|borç""",
    "abono": """
        abono|abonos|haber|crédito|créditos|ingresos|entradas|credit|credit amount|paid in|money in|deposits|deposit|deposit amt|credits|depósitos|payments in|additions|dépôts et crédits|gutschriften|zu ihren gunsten|lodgements|сума зарахування|haben
        gutschrift|entrate|avere|accrediti|entrées|abonament|aboamento|uznania|uznanie|ve prospěch|uplata|potražuje|dobro|jóváírás
        кредит|πίστωση|kreedit|kredīts|kreditas|insättning|приход|wpływy|ind|inn|inn på konto|alacak""",
    "saldo": """
        saldo|saldo disponible|disponible|balance|running balance|runningbalance|account balance|solde|kontostand|saldo nach buchung|saldo contabile
        saldo contabilístico|saldo na mutatie|saldo na trn|saldoa|saldo po operacji|saldo po transakcji|zůstatek|zostatok|stanje|egyenleg
        sold|салдо|остаток|залишок після операції|залишок|υπόλοιπο|jääk|atlikums|likutis|bokfört saldo|bakiye""",
    "sentido": """
        debit/credit|credit/debit|creditdebet|creditdebit|dr/cr|cr/dr|d/c|c/d|debe/haber|d/h|soll/haben|af bij|af/bij|sens|signo
        bevétel/kiadás|terhelés/jóváírás|дебит/кредит|πρόσημο ποσού|deebet/kreedit|deebet/kreedit (d/c)|debets/kredīts|d/k|c/d
        debetas/kreditas|wn/ma|inn/ut""",
    "comision": "fee|comisión|commission|gebühr",
    "moneda": """
        divisa|moneda|currency|devise|währung|waehrung|buchungswährung|moeda|divisa importe|munt|valutacode|waluta|měna|mena|devizanem
        tranzakció devizaneme|валюта|валута|νόμισμα|valuuta|valūta|valiuta|valuta""",
    "estado": "state|status|estado|état|stato|stav|állapot|статус|κατάσταση",
}
ALIAS: dict[str, tuple[str, ...]] = {k: tuple(dict.fromkeys(normalize_name(a) for linea in v.split("\n") for a in linea.split("|") if a.strip()))
                                     for k, v in _NOMBRES.items()}
# Un importe ya con la comisión descontada: no se resta otra vez.
NETOS = {normalize_name(n) for n in ("net", "net amount", "netto", "neto")}
TODOS = frozenset(a for v in ALIAS.values() for a in v)

RESTA = {normalize_name(s).upper() for s in (
    "D|DR|DB|DEB|DEBIT|DBIT|DÉBITO|DEBE|DEBET|DEBETS|DEBETAS|CARGO|AF|S|SOLL|OUT|OUTFLOW|KIADÁS|TERHELÉS|ДЕБИТ|Δ|Χ|WITHDRAWAL|EXPENSE|"
    "GASTO|USCITA|SAÍDA|SORTIE|WN|UT|T|-").split("|")}
SUMA = {normalize_name(s).upper() for s in (
    "C|CR|CRED|CREDIT|CRDT|CRÉDITO|K|KREDIT|KREEDIT|KREDITS|KREDITAS|H|HABER|ABONO|BIJ|HABEN|IN|INFLOW|BEVÉTEL|JÓVÁÍRÁS|КРЕДИТ|Π|DEPOSIT|"
    "INCOME|INGRESO|ENTRATA|ENTRADA|ENTRÉE|MA|INN|J|+").split("|")}
