from reports.tables import format_users, format_orders, format_invoices
def test_empty_lists():
    assert format_users([]) == "| id | name | email |\n|----|------|-------|"
def test_wide_cell():
    out = format_orders([{"order": 1, "user": "x" * 12, "total": 1}])
    assert out.splitlines()[2] == "| 1     | xxxxxxxxxxxx | 1.00  |"
def test_invoice_flags():
    out = format_invoices([{"invoice": 1, "due": "d", "paid": False}])
    assert out.splitlines()[2].endswith("| no   |")
