"""Dates and numbers in words, in English and Gujarati, as written on school certificates.

English: ``15 June 2010`` -> ``Fifteenth June Two Thousand Ten``.
Gujarati: ``15 June 2010`` -> ``પંદર જૂન બે હજાર દસ``.

Gujarati numbers 1-99 are irregular and are listed in full. Spellings follow common
school-certificate usage; regional variants exist and should be checked by the school.
"""

from __future__ import annotations

import datetime as dt

from app.documents.formatting import number_in_words

# fmt: off
GU_1_99 = (
    "",
    "એક", "બે", "ત્રણ", "ચાર", "પાંચ", "છ", "સાત", "આઠ", "નવ", "દસ",
    "અગિયાર", "બાર", "તેર", "ચૌદ", "પંદર", "સોળ", "સત્તર", "અઢાર", "ઓગણીસ", "વીસ",
    "એકવીસ", "બાવીસ", "તેવીસ", "ચોવીસ", "પચ્ચીસ", "છવ્વીસ", "સત્તાવીસ", "અઠ્ઠાવીસ", "ઓગણત્રીસ", "ત્રીસ",
    "એકત્રીસ", "બત્રીસ", "તેત્રીસ", "ચોત્રીસ", "પાંત્રીસ", "છત્રીસ", "સાડત્રીસ", "આડત્રીસ", "ઓગણચાલીસ", "ચાલીસ",
    "એકતાલીસ", "બેતાલીસ", "તેતાલીસ", "ચુંમાલીસ", "પિસ્તાલીસ", "છેતાલીસ", "સુડતાલીસ", "અડતાલીસ", "ઓગણપચાસ", "પચાસ",
    "એકાવન", "બાવન", "ત્રેપન", "ચોપન", "પંચાવન", "છપ્પન", "સત્તાવન", "અઠ્ઠાવન", "ઓગણસાઠ", "સાઠ",
    "એકસઠ", "બાસઠ", "ત્રેસઠ", "ચોસઠ", "પાંસઠ", "છાસઠ", "સડસઠ", "અડસઠ", "અગણોસિત્તેર", "સિત્તેર",
    "એકોતેર", "બોતેર", "તોતેર", "ચુમોતેર", "પંચોતેર", "છોતેર", "સિત્યોતેર", "ઇઠ્યોતેર", "ઓગણાએંસી", "એંસી",
    "એક્યાસી", "બ્યાસી", "ત્યાસી", "ચોર્યાસી", "પંચાસી", "છ્યાસી", "સિત્યાસી", "ઈઠ્યાસી", "નેવ્યાસી", "નેવું",
    "એકાણું", "બાણું", "ત્રાણું", "ચોરાણું", "પંચાણું", "છન્નું", "સત્તાણું", "અઠ્ઠાણું", "નવ્વાણું",
)
GU_MONTHS = (
    "જાન્યુઆરી", "ફેબ્રુઆરી", "માર્ચ", "એપ્રિલ", "મે", "જૂન",
    "જુલાઈ", "ઓગસ્ટ", "સપ્ટેમ્બર", "ઓક્ટોબર", "નવેમ્બર", "ડિસેમ્બર",
)
EN_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_EN_ORDINAL = {
    1: "First", 2: "Second", 3: "Third", 4: "Fourth", 5: "Fifth", 6: "Sixth", 7: "Seventh",
    8: "Eighth", 9: "Ninth", 10: "Tenth", 11: "Eleventh", 12: "Twelfth", 13: "Thirteenth",
    14: "Fourteenth", 15: "Fifteenth", 16: "Sixteenth", 17: "Seventeenth", 18: "Eighteenth",
    19: "Nineteenth", 20: "Twentieth", 30: "Thirtieth",
}
# fmt: on
assert len(GU_1_99) == 100


def en_ordinal(n: int) -> str:
    """1..31 -> First .. Thirty-First."""
    if n in _EN_ORDINAL:
        return _EN_ORDINAL[n]
    tens, ones = divmod(n, 10)
    return f"{number_in_words(tens * 10)}-{_EN_ORDINAL[ones]}"


def gu_number_in_words(n: int) -> str:
    """Indian system in Gujarati: 1,25,430 -> એક લાખ પચ્ચીસ હજાર ચારસો ત્રીસ."""
    if n == 0:
        return "શૂન્ય"
    if n < 0:
        return "ઓછા " + gu_number_in_words(-n)
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1000)
    hundred, n = divmod(n, 100)
    if crore:
        parts.append(gu_number_in_words(crore) + " કરોડ")
    if lakh:
        parts.append(GU_1_99[lakh] + " લાખ")
    if thousand:
        parts.append(GU_1_99[thousand] + " હજાર")
    if hundred:
        parts.append(GU_1_99[hundred] + "સો")
    if n:
        parts.append(GU_1_99[n])
    return " ".join(parts)


def gu_year_in_words(year: int) -> str:
    """1998 -> ઓગણીસસો અઠ્ઠાણું (as spoken); 2010 -> બે હજાર દસ."""
    if 1100 <= year <= 1999:
        hundreds, rest = divmod(year, 100)
        return GU_1_99[hundreds] + "સો" + (" " + GU_1_99[rest] if rest else "")
    return gu_number_in_words(year)


def en_year_in_words(year: int) -> str:
    """1998 -> Nineteen Ninety-Eight; 1900 -> Nineteen Hundred; 2010 -> Two Thousand Ten."""
    if 1100 <= year <= 1999:
        hundreds, rest = divmod(year, 100)
        return number_in_words(hundreds) + (" " + number_in_words(rest) if rest else " Hundred")
    return number_in_words(year)


def date_in_words(d: dt.date | None, lang: str = "en") -> str:
    if d is None:
        return ""
    if lang == "gu":
        return f"{GU_1_99[d.day]} {GU_MONTHS[d.month - 1]} {gu_year_in_words(d.year)}"
    return f"{en_ordinal(d.day)} {EN_MONTHS[d.month - 1]} {en_year_in_words(d.year)}"
