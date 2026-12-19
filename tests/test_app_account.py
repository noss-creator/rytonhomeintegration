"""The Ryton Home app's account: the password, the set-up code and the emailed codes."""

import pytest

from engine.app_account import (
    CODE_SECONDS,
    CODE_TRIES,
    EMAILS_AN_HOUR,
    LOCK_SECONDS,
    SETUP_SECONDS,
    SETUP_TRIES,
    WRONG_PASSWORDS,
    AccountError,
    Door,
    check_new_password,
    clean_address,
    clean_email,
    clean_phone_name,
    clean_setup_code,
    matches,
    scramble,
    setup_link,
    show_setup_code,
)


def refused(code):
    return pytest.raises(AccountError, check=lambda err: err.code == code)


# --- what a phone sends -----------------------------------------------------


def test_an_email_is_kept_trimmed_and_in_small_letters():
    assert clean_email("  Family@Example.COM ") == "family@example.com"


@pytest.mark.parametrize("email", ["", "family", "family@", "@example.com", "a b@example.com", "a@b", None, 7, "x" * 200 + "@example.com"])
def test_what_is_not_an_email_is_refused(email):
    with refused("bad_email"):
        clean_email(email)


def test_a_password_needs_eight_characters():
    assert check_new_password("12345678") == "12345678"
    for password in ("1234567", "", None, 12345678, "x" * 201):
        with refused("weak_password"):
            check_new_password(password)


def test_a_phones_name_is_tidied_and_never_empty():
    assert clean_phone_name("  Tatty's   iPhone ") == "Tatty's iPhone"
    assert clean_phone_name("") == "A phone"
    assert clean_phone_name(None) == "A phone"
    assert len(clean_phone_name("x" * 500)) == 60


# --- the password -----------------------------------------------------------


def test_a_scrambled_password_matches_only_itself():
    kept = scramble("correct horse")
    assert matches("correct horse", kept)
    assert not matches("correct horsf", kept)
    assert not matches("", kept)
    assert not matches(None, kept)


def test_the_password_is_not_in_what_is_kept_and_two_scrambles_differ():
    one, two = scramble("correct horse"), scramble("correct horse")
    assert "correct horse" not in str(one)
    assert one["hash"] != two["hash"] and one["salt"] != two["salt"]
    assert matches("correct horse", one) and matches("correct horse", two)


def test_what_was_kept_wrongly_matches_nothing():
    assert not matches("correct horse", None)
    assert not matches("correct horse", {})
    assert not matches("correct horse", {"salt": "zz", "hash": "zz", "n": 2, "r": 8, "p": 1})


# --- the set-up code --------------------------------------------------------


def test_a_set_up_code_is_used_once():
    door = Door()
    code, until = door.new_setup_code(1000)
    assert until == 1000 + SETUP_SECONDS
    assert door.setup_code(1001) == (code, until)
    door.use_setup_code(code, 1002)
    assert door.setup_code(1003) is None
    with refused("bad_code"):
        door.use_setup_code(code, 1003)


def test_a_set_up_code_is_typed_with_or_without_its_dash_in_any_case():
    door = Door()
    code, _ = door.new_setup_code(0)
    shown = show_setup_code(code)
    assert len(shown) == len(code) + 1 and shown[5] == "-"
    assert clean_setup_code(f" {shown.lower()} ") == code
    door.use_setup_code(shown.lower(), 1)


def test_a_set_up_code_runs_out():
    door = Door()
    code, _ = door.new_setup_code(0)
    with refused("bad_code"):
        door.use_setup_code(code, SETUP_SECONDS)


def test_with_no_set_up_code_out_every_code_is_refused():
    with refused("bad_code"):
        Door().use_setup_code("ABCDEFGHJK", 0)


def test_wrong_tries_end_the_set_up_code_that_is_out():
    door = Door()
    code, _ = door.new_setup_code(0)
    for _ in range(SETUP_TRIES):
        with refused("bad_code"):
            door.use_setup_code("WRONGWRONG", 1)
    with refused("bad_code"):
        door.use_setup_code(code, 2)


def test_a_new_set_up_code_takes_the_place_of_the_old():
    door = Door()
    old, _ = door.new_setup_code(0)
    new, _ = door.new_setup_code(1)
    assert old != new
    with refused("bad_code"):
        door.use_setup_code(old, 2)
    door.use_setup_code(new, 3)


def test_a_set_up_code_has_no_letters_that_look_like_digits():
    door = Door()
    for _ in range(200):
        code, _ = door.new_setup_code(0)
        assert len(code) == 10
        assert not set(code) & set("01IO")


# --- wrong passwords --------------------------------------------------------


def test_wrong_passwords_lock_signing_in_for_a_while():
    door = Door()
    for n in range(WRONG_PASSWORDS - 1):
        door.wrong_password(n)
        door.check_not_locked(n)
    door.wrong_password(10)
    with refused("locked") as caught:
        door.check_not_locked(11)
    assert 0 < caught.value.retry_after <= LOCK_SECONDS
    door.check_not_locked(10 + LOCK_SECONDS)


def test_wrong_passwords_far_apart_do_not_lock():
    door = Door()
    for n in range(WRONG_PASSWORDS * 3):
        door.wrong_password(n * LOCK_SECONDS)
        door.check_not_locked(n * LOCK_SECONDS)


def test_a_right_password_starts_the_count_again():
    door = Door()
    for n in range(WRONG_PASSWORDS - 1):
        door.wrong_password(n)
    door.right_password()
    for n in range(WRONG_PASSWORDS - 1):
        door.wrong_password(100 + n)
    door.check_not_locked(200)


# --- emailed codes ----------------------------------------------------------


def test_an_emailed_code_signs_one_phone_in_once():
    door = Door()
    name, code = door.new_challenge("sign_in", "Mommy's phone", 0)
    assert len(code) == 6 and code.isdigit()
    assert door.answer(name, code, "sign_in", 1) == "Mommy's phone"
    with refused("bad_code"):
        door.answer(name, code, "sign_in", 2)


def test_a_code_typed_with_spaces_is_taken():
    door = Door()
    name, code = door.new_challenge("sign_in", "A phone", 0)
    assert door.answer(name, f" {code[:3]} {code[3:]} ", "sign_in", 1) == "A phone"


def test_an_emailed_code_runs_out():
    door = Door()
    name, code = door.new_challenge("sign_in", "A phone", 0)
    with refused("expired"):
        door.answer(name, code, "sign_in", CODE_SECONDS)


def test_a_code_for_signing_in_does_not_reset_the_password():
    door = Door()
    name, code = door.new_challenge("sign_in", "A phone", 0)
    with refused("bad_code"):
        door.answer(name, code, "reset", 1)
    # And it is still good for what it was sent for.
    assert door.answer(name, code, "sign_in", 2) == "A phone"


def test_wrong_tries_end_an_emailed_code():
    door = Door()
    name, code = door.new_challenge("sign_in", "A phone", 0)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(CODE_TRIES - 1):
        with refused("bad_code"):
            door.answer(name, wrong, "sign_in", 1)
    with refused("expired"):
        door.answer(name, wrong, "sign_in", 1)
    with refused("bad_code"):
        door.answer(name, code, "sign_in", 2)


def test_only_so_many_emails_an_hour():
    door = Door()
    for n in range(EMAILS_AN_HOUR):
        door.new_challenge("sign_in", "A phone", n)
    with refused("too_many_emails") as caught:
        door.new_challenge("sign_in", "A phone", 100)
    assert 0 < caught.value.retry_after <= 3600
    door.new_challenge("sign_in", "A phone", 3600 + EMAILS_AN_HOUR)


def test_an_email_that_could_not_be_sent_is_not_counted():
    door = Door()
    for n in range(EMAILS_AN_HOUR * 3):
        name, code = door.new_challenge("sign_in", "A phone", n)
        door.forget_challenge(name)
        with refused("bad_code"):
            door.answer(name, code, "sign_in", n)


def test_an_empty_challenge_is_answered_by_no_code():
    door = Door()
    name = Door.empty_challenge()
    with refused("bad_code"):
        door.answer(name, "123456", "reset", 0)
    for bad in (None, 5, ""):
        with refused("bad_code"):
            door.answer(bad, "123456", "reset", 0)


def test_two_phones_signing_in_at_once_each_have_their_own_code():
    door = Door()
    one, code_one = door.new_challenge("sign_in", "One", 0)
    two, code_two = door.new_challenge("sign_in", "Two", 1)
    assert one != two
    assert door.answer(two, code_two, "sign_in", 2) == "Two"
    assert door.answer(one, code_one, "sign_in", 3) == "One"


# --- the QR code and addresses -----------------------------------------------


def test_the_set_up_link_holds_the_code_and_where_the_house_is():
    from urllib.parse import parse_qs, urlsplit

    link = setup_link("ABCDEFGHJK", "house-1", "Cohen & family", "http://192.168.1.20:8123", "https://cohen.example.com")
    parts = urlsplit(link)
    assert (parts.scheme, parts.netloc) == ("rytonhome", "setup")
    assert parse_qs(parts.query) == {
        "v": ["1"],
        "c": ["ABCDEFGHJK"],
        "h": ["house-1"],
        "n": ["Cohen & family"],
        "i": ["http://192.168.1.20:8123"],
        "o": ["https://cohen.example.com"],
    }


def test_a_house_with_no_outside_address_leaves_it_out():
    assert "o=" not in setup_link("ABCDEFGHJK", "house-1", "Home", "http://192.168.1.20:8123", None)


def test_an_address_is_kept_with_no_path_and_no_ending_slash():
    assert clean_address(" https://cohen.example.com/ ") == "https://cohen.example.com"
    assert clean_address("http://192.168.1.20:8123") == "http://192.168.1.20:8123"
    for bad in ("cohen.example.com", "ftp://x.example.com", "https://x.example.com/lovelace", "", None, 5, "https://"):
        assert clean_address(bad) is None


def test_a_challenge_that_takes_any_code_is_not_emailed_and_is_good_once():
    door = Door()
    for _ in range(EMAILS_AN_HOUR + 2):
        name, code = door.new_challenge("sign_in", "A reviewer", 0, any_code=True)
        assert code is None
    assert door.answer(name, "000000", "sign_in", 1) == "A reviewer"
    with pytest.raises(AccountError):
        door.answer(name, "000000", "sign_in", 2)
    # It does not answer a reset, and it runs out like any other.
    name, _ = door.new_challenge("sign_in", "A reviewer", 0, any_code=True)
    with pytest.raises(AccountError):
        door.answer(name, "000000", "reset", 1)
    with pytest.raises(AccountError) as refused:
        door.answer(name, "000000", "sign_in", CODE_SECONDS)
    assert refused.value.code == "expired"
    # None of them counted as an email.
    door.new_challenge("sign_in", "A phone", 0)


def test_an_installs_id_is_taken_only_as_the_app_makes_it():
    from engine.app_account import clean_install

    assert clean_install("a1b2c3d4-e5f6-4a7b-8c9d-0123456789ab") == "a1b2c3d4-e5f6-4a7b-8c9d-0123456789ab"
    assert clean_install("short") is None
    assert clean_install("x" * 65) is None
    assert clean_install("has spaces in it, and more") is None
    assert clean_install(None) is None
    assert clean_install(12345678901234567890) is None


def test_the_second_wrong_password_for_an_email_warns_its_person_once_an_hour():
    door = Door()
    assert door.warn_due("a@example.com", 0) is False
    # Another person's wrong password is counted apart.
    assert door.warn_due("b@example.com", 1) is False
    assert door.warn_due("a@example.com", 2) is True
    # Not again within the hour, however many more.
    assert door.warn_due("a@example.com", 3) is False
    assert door.warn_due("a@example.com", 4) is False
    # After the hour, at the second once more.
    assert door.warn_due("a@example.com", 4000) is False
    assert door.warn_due("a@example.com", 4001) is True


def test_the_right_password_forgets_the_wrong_ones_for_that_email():
    door = Door()
    assert door.warn_due("a@example.com", 0) is False
    door.right_for("a@example.com")
    assert door.warn_due("a@example.com", 1) is False


def test_two_wrong_passwords_do_not_lock_signing_in():
    door = Door()
    for n in range(5):
        door.wrong_password(n)
    door.check_not_locked(6)


def test_a_kiosk_code_is_for_one_tablet_and_one_use():
    from engine.app_account import Door

    door = Door()
    code, until = door.new_kiosk_code("Kitchen tablet", 1000.0)
    assert door.kiosk_code("not it", 1001.0) is None
    # Checked, it is still there; used, it is gone.
    assert door.kiosk_code(code.lower(), 1001.0) == "Kitchen tablet"
    assert door.kiosk_code(code, 1002.0, use=True) == "Kitchen tablet"
    assert door.kiosk_code(code, 1003.0) is None
    # One that ran out is refused.
    late, until = door.new_kiosk_code("Den tablet", 2000.0)
    assert door.kiosk_code(late, until + 1) is None


def test_a_kiosk_has_no_email_or_password_and_is_found_by_its_user():
    from engine import app_people as people

    kept = {"people": []}
    kiosk = people.add_kiosk(kept, "Kitchen tablet", "2026-12-19T10:00:00+00:00")
    kiosk["user_id"] = "user-1"
    assert people.by_user(kept, "user-1") is kiosk
    # It is no person with a login: the home still has no account, and nobody to email.
    assert people.joined(kept) == [] and people.emails(kept) == []
    shown = people.shown(kiosk)
    assert shown["kiosk"] is True and shown["name"] == "Kitchen tablet" and shown["invited"] is False
    assert people.kiosks(kept) == [kiosk]
