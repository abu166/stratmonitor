def russian_count(value, singular, few, many):
    last, last_two = abs(value) % 10, abs(value) % 100
    if 11 <= last_two <= 14:
        word = many
    elif last == 1:
        word = singular
    elif 2 <= last <= 4:
        word = few
    else:
        word = many
    return f"{value}\u00a0{word}"
