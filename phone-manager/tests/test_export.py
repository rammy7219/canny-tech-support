import csv

from canny_phone.export import write_csv, write_pdf


def test_csv_round_trip_and_formulas(tmp_path):
    out = tmp_path / "a.csv"
    write_csv(out, ["A", "B"], [["=1+1", "+44 7123 456789"], ["+cmd|x", "Café\nnew, line"], ["@x", ""], ["", "-5"]])
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    with open(out, encoding="utf-8-sig", newline="") as handle:
        assert list(csv.reader(handle)) == [["A", "B"], ["'=1+1", "+44 7123 456789"], ["'+cmd|x", "Café\nnew, line"],
                                            ["'@x", ""], ["", "-5"]]


def test_pdf(tmp_path, qapp):
    out = tmp_path / "a.pdf"
    write_pdf(out, "Messages", ["From", "Text"], [["Ada", f"<b>raw</b> {n}\nline two"] for n in range(450)])
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and data.count(b"/Type /Page\n") > 3
    write_pdf(tmp_path / "empty.pdf", "Nothing", ["A"], [])
    assert not list(tmp_path.glob("*.part"))
