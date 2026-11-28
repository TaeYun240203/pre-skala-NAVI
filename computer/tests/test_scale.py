from scale import model_size, to_real


def test_q1_already_fits():
    assert model_size(1280, 800) == (1280, 800)
    assert model_size(1024, 768) == (1024, 768)


def test_q2_resize():
    assert model_size(1512, 982) == (1232, 800)
    assert model_size(1920, 1080) == (1280, 720)
    assert model_size(10_000, 1) == (1280, 1)


def test_q3_coordinates():
    real, model = (1512, 982), (1232, 800)
    assert to_real(0, 0, real, model) == (0, 0)
    assert to_real(616, 400, real, model) == (756, 491)
    assert to_real(1231, 799, real, model) == (1511, 981)


def test_q4_same_size():
    assert to_real(512, 300, (1280, 800), (1280, 800)) == (512, 300)
