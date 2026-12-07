"""_generate_logo must create a placeholder, never overwrite a real logo."""

from app.services.component_service import _generate_logo

REAL_LOGO = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><title>real</title></svg>\n'


def test_generates_a_placeholder_when_there_is_no_logo(tmp_path):
    rel = _generate_logo("nyxus", tmp_path)

    assert rel == "logos/logo.svg"
    svg = (tmp_path / "logos" / "logo.svg").read_text()
    assert ">NY<" in svg  # initials of "nyxus"


def test_keeps_an_existing_logo_untouched(tmp_path):
    logos = tmp_path / "logos"
    logos.mkdir()
    (logos / "logo.svg").write_text(REAL_LOGO)

    rel = _generate_logo("nyxus", tmp_path)

    assert rel == "logos/logo.svg"
    assert (logos / "logo.svg").read_text() == REAL_LOGO
