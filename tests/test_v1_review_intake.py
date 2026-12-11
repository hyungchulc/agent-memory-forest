"""Intake and masking after the 1.0.0b2 review: values the contract masks that the release kept in full.

A card number beside another number, a colon or a comma; an IBAN before a short word or typed in lower
case; a PIN or a code under a quoted key; a PGP private key block; and one unreadable transcript, which
no longer stops a sweep. Every number is made up: the published test card 4111 1111 1111 1111 and the
published example IBANs of the IBAN registry.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

from test_v1_intake import IntakeTestCase, record  # noqa: E402

from memory_forest import credentials, numbers  # noqa: E402
from memory_forest.config import DEFAULT_CONFIG  # noqa: E402

CARD = "4111 1111 1111 1111"
CARD_DIGITS = "4111111111111111"
IBAN_ES = "ES91 2100 0418 4502 0005 1332"  # 24 characters: a whole number of groups of four
IBAN_DE = "DE89370400440532013000"
HEX_ID = "aa04f8c8a7e620206dfb"  # made up; the shape of a turn's id, and it passes the IBAN check


def shown(text: str) -> str:
    return credentials.shown(text, config=DEFAULT_CONFIG, ledger=None)


class CardNumberTests(unittest.TestCase):
    def test_a_card_number_followed_by_its_expiry_or_a_date_is_starred(self) -> None:
        for text in (f"The card {CARD} 12/27 was charged.", f"card {CARD_DIGITS} 12/27",
                     f"Paid with card {CARD} 2051-03-02."):
            with self.subTest(text=text):
                self.assertEqual(dict(numbers.star_numbers(text, config=DEFAULT_CONFIG)[1]), {"card": 1})
                self.assertNotIn(CARD, shown(text))
                self.assertNotIn(CARD_DIGITS, shown(text))

    def test_a_card_number_followed_by_a_colon_is_starred(self) -> None:
        for text in (f"card {CARD}: declined", f"card {CARD_DIGITS}: declined"):
            with self.subTest(text=text):
                self.assertNotIn(CARD, shown(text))
                self.assertNotIn(CARD_DIGITS, shown(text))

    def test_a_card_number_right_after_a_colon_or_a_comma_is_starred(self) -> None:
        for text in (f"card:{CARD_DIGITS}", f"Ilse Varrow,{CARD_DIGITS},2053-03", '{"card":' + CARD_DIGITS + "}"):
            with self.subTest(text=text):
                self.assertNotIn(CARD_DIGITS, shown(text))

    def test_an_account_number_beside_a_colon_is_starred(self) -> None:
        for text in ("account:12345678", "account 12345678: closed"):
            with self.subTest(text=text):
                self.assertNotIn("12345678", shown(text))


class IbanTests(unittest.TestCase):
    def test_the_example_ibans_hold(self) -> None:
        self.assertTrue(numbers.iban_holds(IBAN_ES))
        self.assertTrue(numbers.iban_holds(IBAN_DE))
        self.assertTrue(numbers.iban_holds(IBAN_DE.lower().upper()))

    def test_an_iban_of_whole_groups_followed_by_a_short_upper_case_word_is_starred(self) -> None:
        for text in (f"Pay to {IBAN_ES} BIC CAIXESBB", f"IBAN {IBAN_ES} EUR 250", f"IBAN {IBAN_ES} 2051",
                     f"IBAN {IBAN_ES.replace(' ', '')} BIC", f"IBAN {IBAN_ES.replace(' ', '')} OK"):
            with self.subTest(text=text):
                self.assertNotIn(IBAN_ES, shown(text))
                self.assertNotIn(IBAN_ES.replace(" ", ""), shown(text))
        # The same IBAN before a lower-case word is starred today: the word after it decides.
        self.assertNotIn(IBAN_ES, shown(f"Pay to {IBAN_ES} by Friday"))

    def test_an_iban_typed_in_lower_case_after_its_word_is_starred(self) -> None:
        for text in (f"my iban is {IBAN_DE.lower()}", "IBAN de89 3704 0044 0532 0130 00",
                     f"account {IBAN_DE.lower()}"):
            with self.subTest(text=text):
                self.assertEqual(dict(numbers.star_numbers(text, config=DEFAULT_CONFIG)[1]), {"iban": 1})

    def test_a_random_id_that_passes_the_check_stays_whole(self) -> None:
        # A turn's id is 20 random hexadecimal digits, and one in some 1,700 passes the IBAN check.
        self.assertTrue(numbers.iban_holds(HEX_ID.upper()))
        for text in (HEX_ID, f"The turn {HEX_ID} was stored."):
            with self.subTest(text=text):
                self.assertEqual(shown(text), text)
        answer = {"id": HEX_ID, "stored": "written", "ids": [HEX_ID]}
        self.assertEqual(credentials.shown(answer, config=DEFAULT_CONFIG, ledger=None), answer)

    def test_words_after_a_short_code_are_no_iban(self) -> None:
        for text in ("PR02 fixes the path here", "PR73 adds some more text"):
            with self.subTest(text=text):
                self.assertTrue(numbers.iban_holds(text.upper()))
                self.assertEqual(shown(text), text)


class PrivateKeyTests(unittest.TestCase):
    def test_a_pgp_private_key_block_is_masked(self) -> None:
        body = "lQOYBGabcdEF1234567890abcdEF1234567890"
        block = ("-----BEGIN PGP " + "PRIVATE KEY BLOCK-----\n\n" + body + "\n=abcd\n-----END PGP "
                 + "PRIVATE KEY BLOCK-----")
        self.assertNotIn(body, shown("Here is my key:\n" + block + "\nkeep it safe"))


class QuotedLabelTests(unittest.TestCase):
    def test_a_pin_or_a_code_under_a_quoted_key_is_masked(self) -> None:
        for key, value in (("pin", "4821"), ("pin", 4821), ("otp", "482199"), ("passcode", "4821"), ("cvv", "123"),
                           ("gate code", "4821"), ("verification code", "482199")):
            text = json.dumps({key: value})
            with self.subTest(text=text):
                self.assertNotIn(str(value), shown(text))
        # The same words without the quotes are masked today, and so is a quoted secret name.
        self.assertNotIn("4821", shown("pin: 4821"))
        self.assertNotIn("hunter22", shown(json.dumps({"password": "hunter22"})))


class LaneTests(IntakeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.source = self.base / "records"
        self.source.mkdir()
        self.root = self.forest(self.tool(self.source))
        self.turn_on(self.root)

    def take(self, *lines: str) -> str:
        (self.source / "day.jsonl").write_text("".join(lines), encoding="utf-8")
        code, out, err = self.invoke(self.root, "--from", "jsonl", "--once")
        self.assertEqual((code, err), (0, ""), out)
        return out

    def test_the_lane_line_keeps_no_card_number_in_full(self) -> None:
        self.take(record(id="t1", text=f"Use my card {CARD} 12/27 for the kiln shelf."),
                  record(id="t2", text=f"The card {CARD_DIGITS}: it was declined."),
                  record(id="t3", text=f"Wire it to {IBAN_ES} BIC CAIXESBB please."))
        lane = self.lane(self.root)
        self.assertEqual(len(self.rows(self.root)), 3)
        self.assertNotIn(CARD, lane)
        self.assertNotIn(CARD_DIGITS, lane)
        self.assertNotIn(IBAN_ES, lane)

    def test_the_lane_line_keeps_no_code_given_as_a_json_field(self) -> None:
        self.take(record(id="t1", text='The bank sent {"otp": "482199"} and the card has {"cvv": "731"}.'))
        lane = self.lane(self.root)
        self.assertNotIn("482199", lane)
        self.assertNotIn("731", lane)


class UnreadableTranscriptTests(IntakeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.source = self.base / "records"
        self.source.mkdir()
        self.root = self.forest(self.tool(self.source))
        self.turn_on(self.root)
        (self.source / "ok.jsonl").write_text(record(id="k1"), encoding="utf-8")

    @unittest.skipIf(os.geteuid() == 0, "the superuser reads every file")
    def test_a_transcript_this_account_cannot_read_does_not_stop_the_others(self) -> None:
        locked = self.source / "a-locked.jsonl"
        locked.write_text(record(id="k2"), encoding="utf-8")
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o600)
        code, _out, err = self.invoke(self.root, "--from", "jsonl", "--once")
        self.assertIn("ses-kiln-1:k1", [row["id"] for row in self.rows(self.root)], f"exit {code}: {err}")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
