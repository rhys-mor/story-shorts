from story_shorts import captions


def test_phrases_max_five_words():
    text = "Once upon a time, a small grey rabbit found a red scarf in the snow and wore it home."
    ps = captions.phrases(text)
    assert ps and all(len(p.split()) <= 5 for p in ps)
    assert " ".join(ps).split() == text.split()
    assert captions.phrases("   ") == []
    assert all(len(p.split()) <= 3 for p in captions.phrases(text, max_words=3))


def test_timed_covers_line():
    ps = captions.phrases("One two three four five six seven eight nine ten, and eleven.")
    t = captions.timed(ps, 2.0, 6.0)
    assert [p for _, _, p in t] == ps
    assert t[0][0] == 2.0 and abs(t[-1][1] - 8.0) < 1e-9
    assert all(abs(a[1] - b[0]) < 1e-9 for a, b in zip(t, t[1:]))
    # longer phrases get more time
    longest = max(t, key=lambda x: len(x[2]))
    shortest = min(t, key=lambda x: len(x[2]))
    assert longest[1] - longest[0] >= shortest[1] - shortest[0]


def test_safe_band_letterbox_inside_band():
    top, bottom = captions.safe_band("16:9", "2.39")
    bar = (1 - (1280 / 2.39) / 720) / 2  # 0.128 of the height
    assert bar <= top < bottom <= 1 - bar


def test_safe_band_vertical_clears_bottom_ui():
    top, bottom = captions.safe_band("9:16", None)
    assert 0 < top < bottom <= 0.83  # the bottom ~17 % is the platform UI zone
    top, bottom = captions.safe_band("16:9", None)
    assert 0 <= top < bottom <= 0.95


def test_render_stays_in_band_and_font_works():
    for aspect, lb, size in (("9:16", None, (720, 1280)), ("16:9", "2.39", (1280, 720))):
        w, h = size
        img = captions.render_caption("a small grey rabbit found a scarf", w, h, aspect, lb)
        assert img.size == (w, h) and img.mode == "RGBA"
        box = img.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
        assert box is not None
        top, bottom = captions.safe_band(aspect, lb)
        assert box[1] >= top * h - 1 and box[3] <= bottom * h + 1
