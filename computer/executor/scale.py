def model_size(width, height):
    ratio = min(1, 1280 / width, 800 / height)
    return max(1, round(width * ratio)), max(1, round(height * ratio))


def to_real(x, y, real_size, model_size):
    width, height = real_size
    model_width, model_height = model_size
    return (
        min(width - 1, max(0, round(x * width / model_width))),
        min(height - 1, max(0, round(y * height / model_height))),
    )
