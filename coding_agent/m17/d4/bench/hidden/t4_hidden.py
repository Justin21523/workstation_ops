import os
def test_answer():
    p = os.path.join(os.getcwd(), "answer.txt")
    assert os.path.exists(p)
    assert open(p).read().strip().lower().replace("`", "") == "46d97f1"
