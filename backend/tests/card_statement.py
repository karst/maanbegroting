"""A made-up credit card statement in the layout ING uses. Every name and amount is invented."""

HEAD = """Afschrift ING Creditcard
Hr T Tester
Voorbeeldstraat 1
1234 AB  VOORBEELD
Periode
{period}
Gekoppelde betaalrekening
NL00 TEST 0000 0000 01
Bestedingsruimte (EUR)
1.000,00
Overeenkomstnummer
9000 1111 2222
Totaal bij (EUR)
{total_in}
Totaal af (EUR)
{total_out}
"""
CHARGE = "Op 05-03-2026 schrijven wij €1.070,00 af van uw betaalrekening met nummer NL00 TEST.\n"
COLUMNS = "Geboekt op Naam / Omschrijving / Mededeling Type Bedrag (EUR)\n"
CARD = "Kaartnummer: 1111 **** **** 2222\n"
REPAYMENT = f"03-03-2026 AFLOSSING Incasso +1.070,00\n{CARD}"
BIKE = f"""20-02-2026 VOORBEELD FIETSEN UTRECHT Betaling -1.000,00
Transactiedatum: 19-02-2026
{CARD}"""
ABROAD = f"""15-02-2026 PAYPAL *DEMO TOOLS 5550001234 Betaling -45,00
Transactiedatum: 14-02-2026
{CARD}Bedrag: 50,00 USD
Koers: 0,90000
Koersopslag (EUR): 0,90
"""
FEE = f"08-02-2026 KAARTBIJDRAGE Kosten -30,00\n{CARD}"
REFUND = f"07-02-2026 DEMOSHOP* AB12CD34EF PARIS Betaling +5,00\n{CARD}"
FOOT = "Dit product valt onder het depositogarantiestelsel.\nPagina 1 van 2\nA-DEMO01\n"

FINAL = (
    HEAD.format(period="04-02-2026 t/m 03-03-2026", total_in="1.075,00", total_out="1.075,00")
    + CHARGE
    + COLUMNS
    + REPAYMENT
    + BIKE
    + FOOT
    + "Afschrift ING Creditcard\nOvereenkomstnummer\n9000 1111 2222\nPeriode\n"
    + "04-02-2026 t/m 03-03-2026\n"
    + COLUMNS
    + ABROAD
    + FEE
    + REFUND
)
# Halfway through the period: no charge announced yet.
CURRENT = (
    HEAD.format(period="04-02-2026 t/m 16-02-2026", total_in="5,00", total_out="75,00")
    + COLUMNS
    + ABROAD
    + FEE
    + REFUND
)
